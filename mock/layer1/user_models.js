// 사용자가 직접 올리거나 GitHub 에서 가져온 모델 패키지를 확인한다.
// 규칙은 Bori_ESP32 docs/PACKAGE_FORMAT.md, docs/USER_MODEL_GUIDE.md 를 따른다.
const zlib = require("zlib");

const PACKAGE_MAX_BYTES = 2 * 1024 * 1024;
const FETCH_TIMEOUT_MS = 20000;
const TASKS = ["classification", "regression", "binary_score"];
const DTYPES = { 1: "int8", 2: "uint8", 3: "int16", 4: "int32", 5: "float32" };
const SECTION = { tensors: 2, labels: 3, demoInput: 4, evalInputs: 6 };
// 저장소 안의 .bin 중 모델 패키지가 아닌 것이 확실한 이름 (ESP-IDF 빌드 결과물)
const NOT_MODELS = new Set(["bootloader.bin", "partition-table.bin", "partition_table.bin", "ota_data_initial.bin"]);

class UserModelError extends Error {
  constructor(code, message, status = 400) {
    super(message);
    this.code = code;
    this.status = status;
  }
}

function notAPackage(bytes) {
  const head = bytes.subarray(0, 64).toString("latin1").trimStart();
  if (head.startsWith("version https://git-lfs")) {
    return "Git LFS 포인터 파일입니다. 패키지를 LFS 없이 일반 Git 으로 커밋해야 합니다.";
  }
  if (head.startsWith("<")) return "HTML 페이지입니다. 저장소 화면이 아니라 파일 링크를 넣어 주세요.";
  if (bytes.subarray(4, 8).toString("latin1") === "TFL3") {
    return "tflite 파일 그대로입니다. bori_package.py build 로 BTF1 패키지(.bin)를 만들어야 합니다.";
  }
  if (bytes.subarray(0, 4).toString("latin1") === "MLP1") {
    return "MLP1 모델은 mlp 펌웨어 전용이라 이 보드(tflm_runtime)에 올릴 수 없습니다.";
  }
  return "BTF1 모델 패키지가 아닙니다.";
}

function readTensor(bytes, offset) {
  const ndim = bytes.readUInt8(offset + 1);
  const shape = [];
  for (let i = 0; i < Math.min(ndim, 6); i += 1) shape.push(bytes.readInt32LE(offset + 4 + i * 4));
  return { dtype: DTYPES[bytes.readUInt8(offset)] || "unknown", shape };
}

// 보드와 L2(app/service/model_flash.py parse_package)가 하는 검사를 L1 에서 먼저 해서 목록에 넣기 전에 거른다.
function inspectPackage(bytes) {
  if (bytes.length < 4 || bytes.subarray(0, 4).toString("latin1") !== "BTF1") {
    throw new UserModelError("invalid_package", notAPackage(bytes));
  }
  if (bytes.length < 64) throw new UserModelError("invalid_package", "패키지 헤더가 잘렸습니다.");
  const version = bytes.readUInt16LE(4);
  const headerSize = bytes.readUInt16LE(6);
  const total = bytes.readUInt32LE(8);
  const crc = bytes.readUInt32LE(12);
  if (version !== 1) throw new UserModelError("invalid_package", `지원하지 않는 패키지 버전입니다: ${version}`);
  if (total > PACKAGE_MAX_BYTES) throw new UserModelError("oversize", `패키지가 ${total}B 라서 모델 칸(2MB)에 들어가지 않습니다.`);
  if (headerSize < 64 || total !== bytes.length) {
    throw new UserModelError("invalid_package", `파일은 ${bytes.length}B 인데 헤더는 ${total}B 라고 합니다. 파일이 잘렸거나 덧붙었습니다.`);
  }
  const actual = zlib.crc32(bytes.subarray(16, total)) >>> 0;
  if (actual !== crc) {
    throw new UserModelError("checksum_mismatch", `crc32 가 다릅니다 (헤더 0x${hex(crc)}, 실제 0x${hex(actual)}). 파일이 손상됐습니다.`);
  }
  const rawId = bytes.subarray(16, 48);
  const end = rawId.indexOf(0);
  if (end <= 0) throw new UserModelError("invalid_package", "model_id 가 비었거나 NUL 로 끝나지 않습니다.");
  const modelId = rawId.subarray(0, end).toString("latin1");
  if (!/^[a-z0-9_]{1,31}$/.test(modelId)) throw new UserModelError("invalid_package", `model_id 형식이 틀렸습니다: ${modelId}`);
  const task = TASKS[bytes.readUInt8(48)] || "unknown";
  const sectionCount = bytes.readUInt8(49);
  const view = {
    modelId,
    task,
    checksum: `0x${hex(crc)}`,
    sizeBytes: total,
    input: null,
    output: null,
    labels: [],
    hasDemo: false,
    evalSamples: 0,
  };
  for (let i = 0; i < sectionCount; i += 1) {
    const at = headerSize + i * 16;
    if (at + 16 > total) throw new UserModelError("invalid_package", "섹션 표가 파일 밖을 가리킵니다.");
    const type = bytes.readUInt32LE(at);
    const offset = bytes.readUInt32LE(at + 4);
    const size = bytes.readUInt32LE(at + 8);
    const count = bytes.readUInt32LE(at + 12);
    if (offset + size > total) throw new UserModelError("invalid_package", `섹션 ${type} 이 파일 밖을 가리킵니다.`);
    if (type === SECTION.tensors && size >= 80) {
      view.input = readTensor(bytes, offset);
      view.output = readTensor(bytes, offset + 40);
    } else if (type === SECTION.labels) {
      view.labels = bytes
        .subarray(offset, offset + size)
        .toString("utf8")
        .split("\0")
        .slice(0, count);
    } else if (type === SECTION.demoInput) {
      view.hasDemo = true;
    } else if (type === SECTION.evalInputs) {
      view.evalSamples = count;
    }
  }
  if (!view.input) throw new UserModelError("invalid_package", "입출력 텐서 정보(tensors 섹션)가 없습니다.");
  return view;
}

function hex(value) {
  return value.toString(16).padStart(8, "0");
}

// GitHub 링크를 파일(raw) 주소나 저장소 위치로 바꾼다.
function resolveGithubLink(text) {
  let url;
  try {
    url = new URL(String(text || "").trim());
  } catch {
    throw new UserModelError("bad_link", "링크 형식이 아닙니다.");
  }
  if (url.protocol !== "https:") throw new UserModelError("bad_link", "https:// 링크만 받습니다.");
  if (url.hostname === "raw.githubusercontent.com") {
    return { kind: "file", url: url.toString(), label: url.pathname.slice(1) };
  }
  if (url.hostname !== "github.com" && url.hostname !== "www.github.com") {
    throw new UserModelError("bad_link", "GitHub 링크(github.com, raw.githubusercontent.com)만 받습니다.");
  }
  const parts = url.pathname.split("/").filter(Boolean).map(decodeURIComponent);
  if (parts.length < 2) throw new UserModelError("bad_link", "저장소 주소가 아닙니다. https://github.com/사용자/저장소 형식이어야 합니다.");
  const owner = parts[0];
  const repo = parts[1].replace(/\.git$/, "");
  const rest = parts.slice(3);
  const encoded = (list) => list.map(encodeURIComponent).join("/");
  if (parts[2] === "blob" && rest.length >= 2) {
    return {
      kind: "file",
      url: `https://raw.githubusercontent.com/${owner}/${repo}/${encoded(rest)}`,
      label: `${owner}/${repo}/${rest.slice(1).join("/")}`,
    };
  }
  if (parts[2] === "raw" && rest.length >= 2) {
    return { kind: "file", url: url.toString(), label: `${owner}/${repo}/${rest.slice(1).join("/")}` };
  }
  if (parts[2] === "releases" && parts[3] === "download") {
    return { kind: "file", url: url.toString(), label: `${owner}/${repo} 릴리스 ${parts.slice(4).join("/")}` };
  }
  if (parts.length === 2 || parts[2] === "tree") {
    return { kind: "repo", owner, repo, ref: rest[0] || "", dir: rest.slice(1).join("/") };
  }
  throw new UserModelError("bad_link", "파일 링크나 저장소 링크가 아닙니다.");
}

function githubHeaders() {
  const headers = { "user-agent": "bori-layer1-mock", accept: "application/vnd.github+json" };
  if (process.env.GITHUB_TOKEN) headers.authorization = `Bearer ${process.env.GITHUB_TOKEN}`;
  return headers;
}

async function fetchWithTimeout(url, options = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    return await fetch(url, { ...options, redirect: "follow", signal: controller.signal });
  } catch (error) {
    const reason = error.name === "AbortError" ? "시간 안에 응답하지 않았습니다" : error.message;
    throw new UserModelError("fetch_failed", `GitHub 에 연결하지 못했습니다 (${reason}).`, 502);
  } finally {
    clearTimeout(timer);
  }
}

async function githubJson(apiPath) {
  const res = await fetchWithTimeout(`https://api.github.com${apiPath}`, { headers: githubHeaders() });
  if (res.status === 404) throw new UserModelError("not_found", "저장소나 브랜치를 찾지 못했습니다. 공개 저장소인지, 주소가 맞는지 확인하세요.", 404);
  if (res.status === 403 || res.status === 429) {
    throw new UserModelError("rate_limited", "GitHub API 호출 한도에 걸렸습니다. 잠시 뒤 다시 하거나 mock 서버에 GITHUB_TOKEN 을 넣어 주세요.", 429);
  }
  if (!res.ok) throw new UserModelError("fetch_failed", `GitHub 이 ${res.status} 로 응답했습니다.`, 502);
  return res.json();
}

// 파일을 받되 2MB 를 넘으면 받는 도중에 끊는다.
async function downloadPackage(url) {
  const res = await fetchWithTimeout(url, { headers: { "user-agent": "bori-layer1-mock" } });
  if (res.status === 404) {
    throw new UserModelError("not_found", "파일을 찾지 못했습니다. 비공개 저장소이거나 경로·브랜치가 틀렸습니다.", 404);
  }
  if (!res.ok) throw new UserModelError("fetch_failed", `파일을 받지 못했습니다 (HTTP ${res.status}).`, 502);
  const declared = Number(res.headers.get("content-length"));
  if (declared > PACKAGE_MAX_BYTES) throw new UserModelError("oversize", `파일이 ${declared}B 라서 2MB 제한을 넘습니다.`, 413);
  const chunks = [];
  let total = 0;
  for await (const chunk of res.body) {
    total += chunk.length;
    if (total > PACKAGE_MAX_BYTES) throw new UserModelError("oversize", "파일이 2MB 제한을 넘습니다.", 413);
    chunks.push(Buffer.from(chunk));
  }
  return Buffer.concat(chunks);
}

// 저장소(프로젝트) 링크: 안에 있는 모델 패키지 후보를 찾는다. default_model.bin 이 있으면 그것만 고른다.
async function findRepoPackages({ owner, repo, ref, dir }) {
  const base = `/repos/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}`;
  const branch = ref || (await githubJson(base)).default_branch;
  const tree = await githubJson(`${base}/git/trees/${encodeURIComponent(branch)}?recursive=1`);
  const prefix = dir ? `${dir.replace(/\/$/, "")}/` : "";
  const blobs = (tree.tree || []).filter((item) => item.type === "blob" && item.path.startsWith(prefix));
  const paths = new Set(blobs.map((item) => item.path));
  const bins = blobs.filter(
    (item) => item.path.endsWith(".bin") && item.size <= PACKAGE_MAX_BYTES && !NOT_MODELS.has(item.path.split("/").pop()),
  );
  const preferred = bins.filter((item) => item.path.endsWith("/default_model.bin") || item.path === "default_model.bin");
  const raw = (filePath) => `https://raw.githubusercontent.com/${owner}/${repo}/${encodeURIComponent(branch)}/${filePath.split("/").map(encodeURIComponent).join("/")}`;
  return {
    branch,
    truncated: !!tree.truncated,
    candidates: (preferred.length ? preferred : bins).map((item) => {
      const folder = item.path.includes("/") ? item.path.slice(0, item.path.lastIndexOf("/") + 1) : "";
      const manifest = `${folder}manifest.json`;
      return {
        path: item.path,
        size: item.size,
        url: raw(item.path),
        manifestUrl: paths.has(manifest) ? raw(manifest) : "",
        webUrl: `https://github.com/${owner}/${repo}/blob/${branch}/${item.path}`,
      };
    }),
  };
}

// 패키지 옆 manifest.json 의 이름·설명. 없거나 깨져 있으면 무시한다.
async function readManifest(url) {
  if (!url) return null;
  try {
    const res = await fetchWithTimeout(url, { headers: { "user-agent": "bori-layer1-mock" } });
    if (!res.ok) return null;
    const manifest = await res.json();
    return {
      name: typeof manifest.name === "string" ? manifest.name : "",
      description: typeof manifest.description === "string" ? manifest.description : "",
    };
  } catch {
    return null;
  }
}

module.exports = {
  PACKAGE_MAX_BYTES,
  UserModelError,
  inspectPackage,
  resolveGithubLink,
  downloadPackage,
  findRepoPackages,
  readManifest,
};
