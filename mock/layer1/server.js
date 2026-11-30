// 폐기된 규격(command/report)을 쓰는 가짜 L1 이다. 실제 스프링 규격은 Bori_1Layer_Server 의
// docs/protocol/l1-l2-websocket.md 이고, 이 서버와 붙이려면 L2 의 .env 에 SPRING_PROTOCOL=legacy 를 넣는다.
const crypto = require("crypto");
const http = require("http");
const os = require("os");
const path = require("path");
const fs = require("fs");
const { WebSocketServer } = require("ws");
const userModels = require("./user_models");

const PORT = Number(process.env.PORT || 8080);
const MAX_BYTES = Number(process.env.ARTIFACT_MAX_BYTES || 100 * 1024 * 1024);
const PUBLIC_DIR = path.join(__dirname, "public");
const MAX_EVENTS = 400;

const FILES = {
  "/": ["index.html", "text/html; charset=utf-8"],
  "/index.html": ["index.html", "text/html; charset=utf-8"],
  "/app.js": ["app.js", "text/javascript; charset=utf-8"],
  "/styles.css": ["styles.css", "text/css; charset=utf-8"],
};

const sampleBytes = Buffer.from("bori layer1 mock artifact\n");
const uartDemoBytes = Buffer.alloc(0);
const artifacts = new Map();
artifacts.set("sample", describeArtifact("sample", sampleBytes));
artifacts.set("uart-demo", describeArtifact("uart-demo", uartDemoBytes));

// 고를 수 있는 모델. 저장소 루트의 models/ 카탈로그를 읽어 패키지(default_model.bin)를 아티팩트로 내준다.
const MODELS_DIR = path.join(__dirname, "..", "..", "models");
const modelViews = loadModels();

function loadModels() {
  let catalog;
  try {
    catalog = JSON.parse(fs.readFileSync(path.join(MODELS_DIR, "catalog.json"), "utf8"));
  } catch {
    return [];
  }
  const views = [];
  for (const entry of catalog.models || []) {
    let bytes;
    try {
      bytes = fs.readFileSync(path.join(MODELS_DIR, entry.model_id, "default_model.bin"));
    } catch {
      continue;
    }
    const artifact = describeArtifact(`model-${entry.model_id}`, bytes);
    artifacts.set(artifact.id, artifact);
    const board = entry.board || {};
    const latency = board.latency_us || {};
    views.push({
      key: entry.model_id,
      source: "catalog",
      id: entry.model_id,
      name: entry.name,
      description: entry.description,
      task: entry.task,
      firmware: entry.firmware,
      packageFormat: entry.package_format,
      sizeBytes: artifact.size,
      checksum: entry.package && entry.package.checksum,
      sha256: artifact.sha256,
      artifactPath: artifact.path,
      input: entry.input && { shape: entry.input.shape, dtype: entry.input.dtype },
      output: entry.output && { shape: entry.output.shape, dtype: entry.output.dtype },
      reference: {
        latencyMs: typeof latency.bench_avg === "number" ? latency.bench_avg / 1000 : null,
        accuracy: typeof board.eval_accuracy === "number" ? board.eval_accuracy : null,
        evalSamples: board.eval_samples || null,
      },
      commercialUse: entry.dataset ? entry.dataset.commercial_use !== false : true,
    });
  }
  return views;
}

// 사용자가 올린 모델. 서버를 다시 켜도 남도록 uploads/ 에 패키지와 목록을 둔다.
const UPLOAD_DIR = path.join(__dirname, "uploads");
const UPLOAD_INDEX = path.join(UPLOAD_DIR, "index.json");
const userModelViews = new Map();

function userModelView(key, artifact, info, meta) {
  const fallback = meta.source === "github" ? `GitHub 에서 가져온 모델 (${meta.label})` : `파일로 직접 올린 모델 (${meta.fileName || "이름 없음"})`;
  return {
    key,
    source: meta.source,
    sourceUrl: meta.sourceUrl || "",
    label: meta.label || "",
    fileName: meta.fileName || "",
    addedAt: meta.addedAt,
    id: info.modelId,
    name: meta.name || info.modelId,
    description: meta.description || fallback,
    task: info.task,
    firmware: "tflm_runtime",
    packageFormat: "BTF1",
    sizeBytes: artifact.size,
    checksum: info.checksum,
    sha256: artifact.sha256,
    artifactPath: artifact.path,
    input: info.input,
    output: info.output,
    labelCount: info.labels.length,
    hasDemo: info.hasDemo,
    evalSamples: info.evalSamples,
    reference: null,
    commercialUse: true,
  };
}

function saveUserIndex() {
  const index = [...userModelViews.values()].map((view) => ({
    key: view.key,
    source: view.source,
    sourceUrl: view.sourceUrl,
    label: view.label,
    fileName: view.fileName,
    addedAt: view.addedAt,
    name: view.name === view.id ? "" : view.name,
    description: view.description,
  }));
  fs.mkdirSync(UPLOAD_DIR, { recursive: true });
  fs.writeFileSync(UPLOAD_INDEX, JSON.stringify(index, null, 2));
}

function registerUserModel(bytes, meta) {
  const info = userModels.inspectPackage(bytes);
  const sha256 = crypto.createHash("sha256").update(bytes).digest("hex");
  const key = `user-${sha256.slice(0, 12)}`;
  const existing = userModelViews.get(key);
  if (existing) return { view: existing, duplicate: true };
  const artifact = describeArtifact(key, bytes);
  artifacts.set(key, artifact);
  const view = userModelView(key, artifact, info, { ...meta, addedAt: meta.addedAt || new Date().toISOString() });
  userModelViews.set(key, view);
  return { view, duplicate: false };
}

function addUserModel(bytes, meta) {
  const result = registerUserModel(bytes, meta);
  if (!result.duplicate) {
    fs.mkdirSync(UPLOAD_DIR, { recursive: true });
    fs.writeFileSync(path.join(UPLOAD_DIR, `${result.view.key}.bin`), bytes);
    saveUserIndex();
    pushModels();
    record({
      direction: "sys",
      connectionId: null,
      piSerial: null,
      messageType: "model",
      summary: `모델 추가 · ${result.view.id} (${result.view.source})`,
      body: { key: result.view.key, id: result.view.id, checksum: result.view.checksum, source: result.view.source, sourceUrl: result.view.sourceUrl },
    });
  }
  return result;
}

function removeUserModel(key) {
  if (!userModelViews.delete(key)) return false;
  artifacts.delete(key);
  fs.rmSync(path.join(UPLOAD_DIR, `${key}.bin`), { force: true });
  saveUserIndex();
  pushModels();
  return true;
}

function loadUserModels() {
  let index = [];
  try {
    index = JSON.parse(fs.readFileSync(UPLOAD_INDEX, "utf8"));
  } catch {
    return;
  }
  for (const meta of Array.isArray(index) ? index : []) {
    try {
      registerUserModel(fs.readFileSync(path.join(UPLOAD_DIR, `${meta.key}.bin`)), meta);
    } catch (error) {
      console.warn(`  올린 모델 ${meta.key} 를 읽지 못해 건너뜁니다: ${error.message}`);
    }
  }
}

function allModels() {
  return [...modelViews, ...[...userModelViews.values()].sort((a, b) => a.addedAt.localeCompare(b.addedAt))];
}

function pushModels() {
  broadcast({ type: "models", models: allModels() });
}

const connections = new Map();
const uiSockets = new Set();
const events = [];
let seq = 0;

function describeArtifact(id, bytes) {
  return {
    id,
    bytes,
    sha256: crypto.createHash("sha256").update(bytes).digest("hex"),
    size: bytes.length,
    path: `/artifacts/${id}`,
  };
}

function lanHosts() {
  let interfaces = {};
  try {
    interfaces = os.networkInterfaces();
  } catch {
    return [];
  }
  const hosts = [];
  for (const list of Object.values(interfaces)) {
    for (const net of list || []) {
      if ((net.family === "IPv4" || net.family === 4) && !net.internal) hosts.push(net.address);
    }
  }
  return hosts;
}

function listenInfo() {
  const hosts = ["127.0.0.1", ...lanHosts()];
  return {
    port: PORT,
    wsUrls: hosts.map((host) => `ws://${host}:${PORT}`),
    httpUrls: hosts.map((host) => `http://${host}:${PORT}`),
    sample: {
      path: "/artifacts/sample",
      sha256: artifacts.get("sample").sha256,
      size: artifacts.get("sample").size,
    },
    uartDemo: {
      path: "/artifacts/uart-demo",
      sha256: artifacts.get("uart-demo").sha256,
      size: artifacts.get("uart-demo").size,
    },
    models: allModels(),
    packageMaxBytes: userModels.PACKAGE_MAX_BYTES,
  };
}

function viewConnection(conn) {
  return {
    id: conn.id,
    piSerial: conn.piSerial,
    remote: conn.remote,
    connectedAt: conn.connectedAt,
    ports: conn.ports,
    reports: conn.reports,
  };
}

function broadcast(message) {
  const data = JSON.stringify(message);
  for (const socket of uiSockets) {
    if (socket.readyState === 1) socket.send(data);
  }
}

function record(partial) {
  const event = { id: `ev-${++seq}`, at: new Date().toISOString(), ...partial };
  events.push(event);
  if (events.length > MAX_EVENTS) events.shift();
  broadcast({ type: "event", event });
  return event;
}

function pushConnections() {
  broadcast({
    type: "connections",
    connections: [...connections.values()].map(viewConnection),
  });
}

function cleanRemote(address) {
  if (!address) return "";
  return address.startsWith("::ffff:") ? address.slice(7) : address;
}

function sendSnapshot(socket) {
  socket.send(
    JSON.stringify({
      type: "snapshot",
      meta: listenInfo(),
      connections: [...connections.values()].map(viewConnection),
      events,
    }),
  );
}

function rejectCommand(reason, detail) {
  record({
    direction: "sys",
    connectionId: null,
    piSerial: null,
    messageType: "note",
    summary: reason,
    body: detail,
  });
}

const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "[::1]"]);

// 브라우저를 127.0.0.1로 열면 artifactUrl도 127.0.0.1이 되는데, 파이에서는 자기 자신을 가리킨다.
function reachableArtifactUrl(artifactUrl, conn) {
  let url;
  try {
    url = new URL(artifactUrl);
  } catch {
    return artifactUrl;
  }
  if (!LOOPBACK_HOSTS.has(url.hostname) || !conn.localHost) return artifactUrl;
  url.hostname = conn.localHost.includes(":") ? `[${conn.localHost}]` : conn.localHost;
  return url.toString();
}

function sendCommand(message) {
  const conn = connections.get(message.connectionId);
  if (!conn || conn.socket.readyState !== 1) {
    rejectCommand("명령을 보낼 파이 소켓이 없습니다.", { connectionId: message.connectionId });
    return;
  }
  const serialCode = typeof message.serialCode === "string" ? message.serialCode.trim() : "";
  const usbSlot = typeof message.usbSlot === "string" ? message.usbSlot.trim() : "";
  const rawArtifactUrl = typeof message.artifactUrl === "string" ? message.artifactUrl.trim() : "";
  const artifactUrl = rawArtifactUrl && reachableArtifactUrl(rawArtifactUrl, conn);
  const sha256 = typeof message.sha256 === "string" ? message.sha256.trim() : "";
  const size = message.size;
  const exec = message.exec;
  if (!serialCode || !usbSlot || !artifactUrl || !sha256 || !Number.isInteger(size) || size < 0) {
    rejectCommand("serialCode, usbSlot, artifactUrl, sha256, size가 필요합니다.", message);
    return;
  }
  if (exec !== undefined && (typeof exec !== "object" || exec === null || Array.isArray(exec))) {
    rejectCommand("exec는 객체여야 합니다.", { exec });
    return;
  }
  const requestId =
    typeof message.requestId === "string" && message.requestId.trim() ? message.requestId.trim() : crypto.randomUUID();
  const command = {
    type: "command",
    requestId,
    serialCode,
    usbSlot,
    payload: {
      artifactUrl,
      sha256,
      size,
      exec: exec || {},
    },
  };
  conn.socket.send(JSON.stringify(command));
  record({
    direction: "out",
    connectionId: conn.id,
    piSerial: conn.piSerial,
    messageType: "command",
    summary: `${serialCode} · ${usbSlot}`,
    body: command,
  });
}

function takePiMessage(conn, raw) {
  let body;
  try {
    body = JSON.parse(raw);
  } catch {
    record({
      direction: "in",
      connectionId: conn.id,
      piSerial: conn.piSerial,
      messageType: "invalid",
      summary: "JSON이 아닙니다",
      body: { raw },
    });
    return;
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) return;

  if (body.type === "initConnect") {
    conn.piSerial = typeof body.piSerial === "string" ? body.piSerial : "";
    conn.ports = Array.isArray(body.ports) ? body.ports : [];
  }
  if (body.type === "report" && typeof body.usbSlot === "string" && body.payload && typeof body.payload === "object") {
    conn.reports[body.usbSlot] = body.payload;
  }

  const summary =
    body.type === "BoriException"
      ? `${body.code || "exception"}${body.usbSlot ? ` · ${body.usbSlot}` : ""}`
      : body.type === "initConnect"
        ? `${conn.piSerial || "시리얼 없음"} · 포트 ${conn.ports.length}`
        : body.type === "report"
          ? `${body.serialCode || ""} · ${body.usbSlot || ""}`
          : body.type || "message";

  record({
    direction: "in",
    connectionId: conn.id,
    piSerial: body.piSerial || conn.piSerial,
    messageType: body.type || "message",
    summary,
    body,
  });
  pushConnections();
}

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, `http://${req.headers.host || "localhost"}`);

  if (req.method === "GET" && url.pathname === "/api/health") {
    res.writeHead(200, { "content-type": "application/json; charset=utf-8" });
    res.end(JSON.stringify({ ok: true }));
    return;
  }

  if (req.method === "GET" && url.pathname.startsWith("/artifacts/")) {
    const id = decodeURIComponent(url.pathname.slice("/artifacts/".length));
    const artifact = artifacts.get(id);
    if (!artifact || !/^[\w-]+$/.test(id)) {
      res.writeHead(404);
      res.end();
      return;
    }
    record({
      direction: "sys",
      connectionId: null,
      piSerial: null,
      messageType: "download",
      summary: `${artifact.path} · ${artifact.size} bytes`,
      body: {
        path: artifact.path,
        sha256: artifact.sha256,
        size: artifact.size,
        remote: cleanRemote(req.socket.remoteAddress),
        userAgent: req.headers["user-agent"] || "",
      },
    });
    res.writeHead(200, {
      "content-type": "application/octet-stream",
      "content-length": artifact.size,
      "cache-control": "no-store",
    });
    res.end(artifact.bytes);
    return;
  }

  if (req.method === "POST" && url.pathname === "/api/models/upload") {
    try {
      const bytes = await readBody(req, userModels.PACKAGE_MAX_BYTES);
      if (bytes.length === 0) throw new userModels.UserModelError("empty", "빈 파일입니다.");
      const fileName = (url.searchParams.get("name") || "").slice(0, 120);
      const { view, duplicate } = addUserModel(bytes, { source: "upload", fileName, label: fileName });
      sendJson(res, duplicate ? 200 : 201, { model: view, duplicate });
    } catch (error) {
      sendModelError(res, error);
    }
    return;
  }

  if (req.method === "POST" && url.pathname === "/api/models/github") {
    try {
      const body = JSON.parse((await readBody(req, 16 * 1024)).toString("utf8") || "{}");
      sendJson(res, 200, await importFromGithub(body));
    } catch (error) {
      sendModelError(res, error);
    }
    return;
  }

  if (req.method === "DELETE" && url.pathname.startsWith("/api/models/")) {
    const key = decodeURIComponent(url.pathname.slice("/api/models/".length));
    if (!removeUserModel(key)) {
      sendJson(res, 404, { error: "직접 올린 모델만 뺄 수 있습니다." });
      return;
    }
    sendJson(res, 200, { ok: true });
    return;
  }

  if (req.method === "POST" && url.pathname === "/api/artifacts") {
    try {
      const bytes = await readBody(req, MAX_BYTES);
      if (bytes.length === 0) {
        res.writeHead(400, { "content-type": "application/json; charset=utf-8" });
        res.end(JSON.stringify({ error: "empty" }));
        return;
      }
      const id = crypto.randomBytes(8).toString("hex");
      const artifact = describeArtifact(id, bytes);
      artifacts.set(id, artifact);
      res.writeHead(201, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
      res.end(JSON.stringify({ id, path: artifact.path, sha256: artifact.sha256, size: artifact.size }));
    } catch (error) {
      const status = error.status || 400;
      res.writeHead(status, { "content-type": "application/json; charset=utf-8" });
      res.end(JSON.stringify({ error: status === 413 ? "too large" : "bad body" }));
    }
    return;
  }

  if (req.method === "GET" && FILES[url.pathname]) {
    const [name, type] = FILES[url.pathname];
    const file = fs.readFileSync(path.join(PUBLIC_DIR, name));
    res.writeHead(200, { "content-type": type, "cache-control": "no-store" });
    res.end(file);
    return;
  }

  res.writeHead(404);
  res.end();
});

const piSockets = new WebSocketServer({ noServer: true });
const uiServer = new WebSocketServer({ noServer: true });

server.on("upgrade", (req, socket, head) => {
  const url = new URL(req.url, "http://localhost");
  const target = url.pathname === "/ui" ? uiServer : piSockets;
  target.handleUpgrade(req, socket, head, (ws) => {
    target.emit("connection", ws, req);
  });
});

piSockets.on("connection", (socket, req) => {
  const conn = {
    id: `pi-${++seq}`,
    socket,
    piSerial: "",
    remote: cleanRemote(req.socket.remoteAddress),
    localHost: cleanRemote(req.socket.localAddress),
    connectedAt: new Date().toISOString(),
    ports: [],
    reports: {},
  };
  connections.set(conn.id, conn);
  record({
    direction: "sys",
    connectionId: conn.id,
    piSerial: null,
    messageType: "connect",
    summary: `${conn.remote} 소켓이 붙었습니다`,
    body: { remote: conn.remote },
  });
  pushConnections();

  socket.on("message", (data) => {
    takePiMessage(conn, data.toString());
  });
  socket.on("close", () => {
    connections.delete(conn.id);
    record({
      direction: "sys",
      connectionId: conn.id,
      piSerial: conn.piSerial || null,
      messageType: "disconnect",
      summary: `${conn.piSerial || conn.remote} 소켓이 끊겼습니다`,
      body: { remote: conn.remote },
    });
    pushConnections();
  });
});

uiServer.on("connection", (socket) => {
  uiSockets.add(socket);
  sendSnapshot(socket);
  socket.on("message", (data) => {
    let message;
    try {
      message = JSON.parse(data.toString());
    } catch {
      return;
    }
    if (!message) return;
    if (message.op === "command") sendCommand(message);
    if (message.op === "clear") {
      events.length = 0;
      broadcast({ type: "clear" });
    }
  });
  socket.on("close", () => {
    uiSockets.delete(socket);
  });
});

function sendJson(res, status, body) {
  res.writeHead(status, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
  res.end(JSON.stringify(body));
}

function sendModelError(res, error) {
  if (error.status === 413 && !(error instanceof userModels.UserModelError)) {
    sendJson(res, 413, { code: "oversize", error: "파일이 2MB 를 넘어서 보드 모델 칸에 들어가지 않습니다." });
    return;
  }
  if (error instanceof userModels.UserModelError) {
    sendJson(res, error.status, { code: error.code, error: error.message });
    return;
  }
  if (error instanceof SyntaxError) {
    sendJson(res, 400, { code: "bad_request", error: "요청 형식이 틀렸습니다." });
    return;
  }
  console.error(error);
  sendJson(res, 500, { code: "server_error", error: `mock 서버 오류: ${error.message}` });
}

// GitHub 파일 링크면 바로 받고, 저장소(프로젝트) 링크면 안에서 패키지를 찾는다. 후보가 여럿이면 고르게 돌려준다.
async function importFromGithub({ url, path: chosen }) {
  const link = userModels.resolveGithubLink(url);
  if (link.kind === "file") {
    const besideManifest = link.url.startsWith("https://raw.githubusercontent.com/") ? link.url.replace(/[^/]+$/, "manifest.json") : "";
    const [bytes, manifest] = await Promise.all([userModels.downloadPackage(link.url), userModels.readManifest(besideManifest)]);
    const { view, duplicate } = addUserModel(bytes, {
      source: "github",
      sourceUrl: String(url).trim(),
      label: link.label,
      name: manifest && manifest.name,
      description: manifest && manifest.description,
    });
    return { model: view, duplicate };
  }
  const found = await userModels.findRepoPackages(link);
  const repoLabel = `${link.owner}/${link.repo}`;
  if (found.candidates.length === 0) {
    throw new userModels.UserModelError(
      "no_package",
      `${repoLabel} (${found.branch}) 에서 모델 패키지(.bin)를 찾지 못했습니다. bori_package.py build 로 만든 default_model.bin 을 커밋했는지 확인하세요.`,
      404,
    );
  }
  const pick = chosen ? found.candidates.find((item) => item.path === chosen) : found.candidates.length === 1 ? found.candidates[0] : null;
  if (!pick) {
    return { choices: found.candidates.map(({ path: filePath, size }) => ({ path: filePath, size })), repo: repoLabel, branch: found.branch };
  }
  const [bytes, manifest] = await Promise.all([userModels.downloadPackage(pick.url), userModels.readManifest(pick.manifestUrl)]);
  const { view, duplicate } = addUserModel(bytes, {
    source: "github",
    sourceUrl: pick.webUrl,
    label: `${repoLabel}/${pick.path}`,
    name: manifest && manifest.name,
    description: manifest && manifest.description,
  });
  return { model: view, duplicate };
}

function readBody(req, limit) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let total = 0;
    let settled = false;
    const fail = (error) => {
      if (settled) return;
      settled = true;
      reject(error);
      req.destroy();
    };
    req.on("data", (chunk) => {
      if (settled) return;
      total += chunk.length;
      if (total > limit) {
        const error = new Error("too large");
        error.status = 413;
        fail(error);
        return;
      }
      chunks.push(chunk);
    });
    req.on("end", () => {
      if (settled) return;
      settled = true;
      resolve(Buffer.concat(chunks));
    });
    req.on("error", (error) => {
      if (settled) return;
      settled = true;
      reject(error);
    });
  });
}

loadUserModels();

server.listen(PORT, "0.0.0.0", () => {
  const info = listenInfo();
  console.log("Bori 1Layer mock");
  console.log(`  모델  기본 ${modelViews.length}개 · 직접 올린 ${userModelViews.size}개`);
  for (const url of info.httpUrls) console.log(`  화면  ${url}`);
  for (const url of info.wsUrls) console.log(`  파이  ${url}`);
});
