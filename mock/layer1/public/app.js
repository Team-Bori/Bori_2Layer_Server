const $ = (selector) => document.querySelector(selector);

const connPill = $("#conn-pill");
const banner = $("#banner");
const boardsEl = $("#boards");
const actionsEl = $("#actions");
const actionError = $("#action-error");
const modelName = $("#model-name");
const modelsEl = $("#models");
const modelDetail = $("#model-detail");
const deployError = $("#deploy-error");
const chartModel = $("#chart-model");
const modelPicker = $("#model-picker");
const addToggle = $("#add-toggle");
const addBody = $("#add-body");
const drop = $("#drop");
const uploadFile = $("#upload-file");
const githubForm = $("#github-form");
const githubUrl = $("#github-url");
const githubSubmit = $("#github-submit");
const githubChoices = $("#github-choices");
const addStatus = $("#add-status");
const selectedStrip = $("#selected-board");
const resultEl = $("#result");
const historyEl = $("#history");
const chartLatency = $("#chart-latency");
const chartAccuracy = $("#chart-accuracy");
const addresses = $("#addresses");
const livePanel = $("#live-panel");
const log = $("#log");
const devPanel = $("#dev");
const devToggle = $("#dev-toggle");

const HISTORY_KEY = "bori-demo-runs";
const HISTORY_MAX = 120;
const SELECTED_KEY = "bori-demo-selected";

function loadSelected() {
  try {
    return sessionStorage.getItem(SELECTED_KEY) || "";
  } catch {
    return "";
  }
}

const ACTIONS = [
  { cmd: "m", title: "보드 확인", desc: "연결 상태, 메모리, 올라간 모델을 확인합니다", eta: "약 1초", expect: "info", timeout: 10 },
  { cmd: "i", title: "한 번 추론", desc: "올라간 모델에 들어 있는 샘플 1개로 추론해 봅니다", eta: "약 1초", expect: "inference", timeout: 10 },
  { cmd: "b", title: "속도 측정", desc: "여러 번 반복해 평균 추론 속도를 잽니다", eta: "약 5초", expect: "bench", timeout: 20 },
  { cmd: "a", title: "정확도 평가", desc: "모델에 들어 있는 샘플 전체로 정확도를 평가합니다", eta: "약 30초", expect: "eval", timeout: 70 },
];
// 모델 올리기는 작업 버튼이 아니라 모델 선택에서 실행한다. 기록·결과에서는 같은 방식으로 다룬다.
const DEPLOY = { cmd: "d", title: "모델 올리기", eta: "약 20초", expect: "info", timeout: 200 };
const ACTION_BY_CMD = Object.fromEntries([...ACTIONS, DEPLOY].map((action) => [action.cmd, action]));

const TASK_LABELS = { classification: "분류", regression: "회귀", binary_score: "이상 점수" };
const LEGACY_MODEL_ID = "mlperf_kws_dscnn_int8"; // 모델 칸을 기록하기 전 실행분은 모두 이 모델이었다

const METRIC_LABELS = [
  ["fps", "fps"],
  ["memPct", "memPct"],
  ["cpuPct", "cpuPct"],
  ["errorRate", "errorRate"],
  ["tempC", "tempC"],
  ["powerW", "powerW"],
];

const state = {
  connections: [],
  meta: null,
  selectedKey: loadSelected(),
  modelPick: "",
  modelOpen: false,
  addOpen: false,
  everOnline: false,
  uiOnline: false,
  running: null,
  history: loadHistory(),
  viewId: "",
  seen: new Set(),
  stick: true,
  liveValues: {},
};

/* ───────────── 화면 소켓 ───────────── */

const socket = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ui`);

socket.addEventListener("open", () => {
  state.uiOnline = true;
  renderAll();
});

socket.addEventListener("close", () => {
  state.uiOnline = false;
  failRunning("mock 서버와 화면 연결이 끊겼습니다. 새로고침해 주세요.");
  renderAll();
});

socket.addEventListener("message", (message) => {
  const body = JSON.parse(message.data);
  if (body.type === "snapshot") {
    state.meta = body.meta;
    state.connections = body.connections;
    for (const event of body.events) appendEvent(event, false);
    renderAddresses();
    renderAll();
    return;
  }
  if (body.type === "connections") {
    state.connections = body.connections;
    renderAll();
    return;
  }
  if (body.type === "models") {
    if (state.meta) state.meta.models = body.models;
    if (state.modelPick && !modelByKey(state.modelPick)) state.modelPick = "";
    renderAll();
    return;
  }
  if (body.type === "event") {
    appendEvent(body.event, true);
    return;
  }
  if (body.type === "clear") clearLog();
});

/* ───────────── 보드 / 연결 ───────────── */

function boardLabelFromSlot(usbSlot) {
  const name = String(usbSlot || "").toLowerCase();
  if (name.includes("espressif") || name.includes("esp32") || (name.includes("1a86") && name.includes("single_serial"))) {
    return "ESP32";
  }
  if (name.includes("stmicroelectronics") || name.includes("stlink")) return "STM32";
  if (name.includes("raspberry") || name.includes("rpi3")) return "Raspberry Pi 3";
  return "알 수 없는 단말";
}

// L2 에 어댑터가 있어서 명령을 보낼 수 있는 기종
const SUPPORTED_KINDS = new Set(["ESP32", "STM32"]);

function isSupportedKind(kind) {
  return SUPPORTED_KINDS.has(kind);
}

function allBoards() {
  const boards = [];
  for (const conn of state.connections) {
    for (const port of conn.ports || []) {
      boards.push({
        key: `${port.serialCode}|${port.usbSlot}`,
        conn,
        port,
        kind: boardLabelFromSlot(port.usbSlot),
      });
    }
  }
  return boards;
}

function selectedBoard() {
  if (!state.selectedKey) return null;
  return allBoards().find((board) => board.key === state.selectedKey) || null;
}

function boardReady(board) {
  return !!board && isSupportedKind(board.kind) && board.port.online;
}

function readyBoards() {
  return allBoards().filter((board) => boardReady(board));
}

// 실행 가능한 보드가 정확히 하나일 때만 대신 골라 준다. 둘 이상이면 사용자가 직접 고른다.
function ensureSelection() {
  if (state.selectedKey) return;
  const ready = readyBoards();
  if (ready.length === 1) selectBoard(ready[0].key, false);
}

function selectBoard(key, remember) {
  state.selectedKey = key;
  state.viewId = "";
  if (remember === false) return;
  try {
    sessionStorage.setItem(SELECTED_KEY, key);
  } catch {
    /* 저장이 막혀도 화면은 동작한다 */
  }
}

function boardRuns(key) {
  return key ? state.history.filter((run) => run.key === key) : [];
}

function shortPi(conn) {
  return conn.piSerial ? conn.piSerial.slice(-6) : conn.remote || "시리얼 대기";
}

function groupByPi(boards) {
  const groups = new Map();
  for (const board of boards) {
    const id = board.conn.id;
    if (!groups.has(id)) groups.set(id, { conn: board.conn, boards: [] });
    groups.get(id).boards.push(board);
  }
  // 실행 가능한 보드가 많은 파이를 위로
  return [...groups.values()].sort((a, b) => b.boards.filter(boardReady).length - a.boards.filter(boardReady).length);
}

function renderBoards() {
  boardsEl.replaceChildren();
  const boards = allBoards();
  if (boards.length === 0) {
    boardsEl.append(
      el("div", { class: "board-empty" }, [
        el("div", { class: "spinner" }),
        el("div", {}, [
          el("strong", {}, ["보드를 찾고 있습니다"]),
          el("p", {}, [state.connections.length ? "파이는 연결됐지만 USB 보드가 보이지 않습니다. ESP32를 파이에 꽂아 주세요." : "파이(2Layer)가 연결되면 꽂혀 있는 보드가 여기에 나타납니다."]),
        ]),
      ]),
    );
    return;
  }

  const ready = readyBoards().length;
  const selected = selectedBoard();
  const summary = el("div", { class: "board-summary" }, [
    el("span", {}, [`보드 ${boards.length}개 · 사용 가능 ${ready}개`]),
  ]);
  if (!selected) {
    summary.append(
      el("strong", { class: "pick-hint" }, [
        state.selectedKey ? "선택했던 보드가 보이지 않습니다. 다른 보드를 고르세요." : ready > 1 ? "실행할 보드를 선택하세요" : "사용 가능한 보드가 없습니다",
      ]),
    );
  }
  boardsEl.append(summary);

  for (const group of groupByPi(boards)) {
    const section = el("section", { class: "pi-group" });
    section.append(
      el("header", { class: "pi-group-head" }, [
        el("strong", {}, [`파이 ${shortPi(group.conn)}`]),
        el("span", {}, [`${group.conn.remote || ""} · 보드 ${group.boards.length}개`]),
      ]),
    );
    const grid = el("div", { class: "board-grid" });
    for (const board of group.boards) grid.append(boardCard(board));
    section.append(grid);
    boardsEl.append(section);
  }
}

function boardCard(board) {
  const supported = isSupportedKind(board.kind);
  const online = board.port.online;
  const isSelected = board.key === state.selectedKey;
  const card = el("button", { class: `board ${online ? "" : "offline"}`, type: "button" });
  card.setAttribute("aria-pressed", isSelected ? "true" : "false");
  card.disabled = !supported || !!state.running;
  const chip = el("div", { class: `chip ${supported ? "" : "dim"}` }, [supported ? board.kind : "?"]);
  const info = el("div", { class: "board-info" });
  info.append(el("strong", {}, [board.kind]));
  info.append(el("span", { class: "board-serial" }, [board.port.serialCode || "시리얼 없음"]));
  const last = boardRuns(board.key).filter((run) => run.ok).slice(-1)[0];
  info.append(
    el("span", { class: "board-sub" }, [last ? `최근 ${ACTION_BY_CMD[last.cmd].title} · ${clock(last.at)}` : "아직 실행한 적 없음"]),
  );
  const badge = !supported ? "지원 예정" : online ? "연결됨" : "연결 끊김";
  const side = el("div", { class: "board-side" }, [el("span", { class: `badge ${!supported ? "muted" : online ? "ok" : "bad"}` }, [badge])]);
  if (isSelected) side.append(el("span", { class: "picked" }, ["✓ 선택됨"]));
  card.append(chip, info, side);
  card.addEventListener("click", () => {
    if (state.running) return;
    selectBoard(board.key);
    renderAll();
  });
  return card;
}

function renderPill() {
  const boards = allBoards();
  const readyCount = readyBoards().length;
  const ready = readyCount > 0;
  let kind = "wait";
  let text = "보드 찾는 중";
  if (!state.uiOnline) {
    kind = "bad";
    text = "화면 연결 끊김";
  } else if (ready) {
    kind = "ok";
    text = readyCount > 1 ? `보드 ${readyCount}개 연결됨` : "보드 연결됨";
  } else if (state.connections.length) {
    kind = "warn";
    text = "파이 연결됨 · 보드 없음";
  }
  connPill.className = `pill ${kind}`;
  connPill.lastElementChild.textContent = text;
}

function renderBanner() {
  if (readyBoards().length > 0) state.everOnline = true;
  const selected = selectedBoard();
  let text = "";
  if (!state.uiOnline) {
    text = "mock 서버와 연결이 끊겼습니다. 서버가 켜져 있는지 확인하고 새로고침해 주세요.";
  } else if (state.selectedKey && !boardReady(selected)) {
    text = state.connections.length
      ? "선택한 보드와의 연결이 끊겼습니다. 다시 인식되면 자동으로 돌아옵니다. 다른 보드를 골라도 됩니다."
      : "파이와의 연결이 끊겼습니다. 다시 연결을 기다리는 중입니다…";
  } else if (state.everOnline && readyBoards().length === 0) {
    text = "사용 가능한 보드가 없습니다. 연결을 확인해 주세요.";
  }
  banner.hidden = !text;
  banner.textContent = text;
}

/* ───────────── 작업 실행 ───────────── */

function renderActions() {
  const board = selectedBoard();
  const ready = boardReady(board);
  const running = state.running;
  actionsEl.replaceChildren();
  for (const action of ACTIONS) {
    const isRunning = running && running.cmd === action.cmd;
    const button = el("button", { class: `action ${isRunning ? "running" : ""}`, type: "button" });
    button.disabled = !ready || !!running;
    const head = el("div", { class: "action-head" }, [el("strong", {}, [action.title])]);
    if (isRunning) {
      head.append(el("span", { class: "elapsed" }, [`${elapsedSeconds(running)}초`]));
    } else {
      head.append(el("span", { class: "eta" }, [action.eta]));
    }
    button.append(head, el("span", { class: "action-desc" }, [action.desc]));
    if (isRunning) button.append(el("span", { class: "bar" }, [el("i")]));
    button.addEventListener("click", () => runAction(action.cmd));
    actionsEl.append(button);
  }
  renderSelectedStrip(board);
  if (!ready && !running) {
    let text = "이 보드는 지금 연결되어 있지 않습니다.";
    if (!board) text = state.selectedKey ? "선택한 보드가 보이지 않습니다. 위에서 다른 보드를 고르세요." : allBoards().length ? "먼저 위에서 실행할 보드를 선택하세요." : "보드가 연결되면 작업을 실행할 수 있습니다.";
    else if (!isSupportedKind(board.kind)) text = "이 보드는 아직 지원하지 않습니다.";
    showActionError(text, true);
  } else if (actionError.dataset.sticky === "1") {
    clearActionError();
  }
}

function renderSelectedStrip(board) {
  selectedStrip.replaceChildren();
  selectedStrip.classList.toggle("none", !board);
  if (!board) {
    selectedStrip.append(el("span", { class: "strip-label" }, ["실행 대상"]), el("strong", { class: "placeholder" }, ["선택된 보드 없음"]));
    return;
  }
  selectedStrip.append(
    el("span", { class: "strip-label" }, ["실행 대상"]),
    el("strong", {}, [`${board.kind} · ${board.port.serialCode || "시리얼 없음"}`]),
    el("span", { class: `badge ${boardReady(board) ? "ok" : "bad"}` }, [boardReady(board) ? "연결됨" : "연결 끊김"]),
  );
}

function elapsedSeconds(running) {
  return Math.floor((Date.now() - running.startedAt) / 1000);
}

function showActionError(text, sticky) {
  actionError.hidden = false;
  actionError.textContent = text;
  actionError.dataset.sticky = sticky ? "1" : "0";
}

function clearActionError() {
  actionError.hidden = true;
  actionError.textContent = "";
  actionError.dataset.sticky = "0";
}

function runAction(cmd) {
  const demo = state.meta && state.meta.uartDemo;
  if (!demo) {
    showActionError("mock 서버가 준비되지 않았습니다. 서버를 재시작해 주세요.", false);
    return;
  }
  startCommand({
    ...ACTION_BY_CMD[cmd],
    artifact: demo,
    exec: { kind: "esp32Uart", command: cmd },
  });
}

function runDeploy(key) {
  const model = modelByKey(key);
  if (!model) return;
  startCommand({
    ...DEPLOY,
    modelId: model.id,
    checksum: (model.checksum || "").toLowerCase(),
    artifact: { path: model.artifactPath, sha256: model.sha256, size: model.sizeBytes },
    exec: { kind: "esp32Model", modelId: model.id },
  });
}

// 작업과 모델 올리기가 같은 길로 나간다: command 한 번 보내고, 같은 보드의 report 를 기다린다.
function startCommand({ cmd, expect, timeout, artifact, exec, modelId, checksum }) {
  const board = selectedBoard();
  const report = cmd === "d" ? showDeployError : showActionError;
  if (!boardReady(board) || state.running) return;
  if (socket.readyState !== 1) {
    report("mock 서버와 연결이 끊겼습니다. 새로고침해 주세요.", false);
    return;
  }
  clearActionError();
  clearDeployError();
  state.viewId = "";
  // 파이가 report 나 BoriException 에 그대로 돌려준다. 이 값으로 내 명령의 답인지 가린다.
  const requestId = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  state.running = {
    requestId,
    cmd,
    expect,
    modelId: modelId || "",
    checksum: checksum || "",
    key: board.key,
    usbSlot: board.port.usbSlot,
    serialCode: board.port.serialCode,
    startedAt: Date.now(),
    timer: window.setInterval(tick, 500),
    deadline: window.setTimeout(
      () => failRunning("보드가 제한 시간 안에 응답하지 않았습니다. 보드와 파이 연결을 확인해 주세요."),
      timeout * 1000,
    ),
  };
  socket.send(
    JSON.stringify({
      op: "command",
      requestId,
      connectionId: board.conn.id,
      serialCode: board.port.serialCode,
      usbSlot: board.port.usbSlot,
      artifactUrl: `${location.origin}${artifact.path}`,
      sha256: artifact.sha256,
      size: artifact.size,
      exec,
    }),
  );
  renderAll();
}

function tick() {
  if (!state.running) return;
  renderActions();
  renderModelDetail();
  renderResult();
}

function stopRunning() {
  const running = state.running;
  if (!running) return null;
  window.clearInterval(running.timer);
  window.clearTimeout(running.deadline);
  state.running = null;
  return running;
}

function failRunning(reason, errorCode) {
  const running = stopRunning();
  if (!running) return;
  recordRun({ running, ok: false, summary: reason, uart: null, errorCode });
}

function finishRunning(uart) {
  const running = stopRunning();
  if (!running) return;
  recordRun({ running, ok: true, summary: "", uart });
}

function handleLiveEvent(event) {
  const running = state.running;
  if (!running || !event) return;
  const body = event.body || {};
  // requestId 를 돌려주지 않는 예전 L2 는 칸 이름으로만 가린다.
  const mine = body.requestId ? body.requestId === running.requestId : body.usbSlot === running.usbSlot;
  if (event.messageType === "report" && mine) {
    const uart = body.payload && body.payload.uart;
    if (!uart) return;
    if (uart.type === "error") {
      failRunning(friendlyError(uart), uart.code);
      return;
    }
    if (uart.type !== running.expect) return;
    if (running.cmd === "d" && running.modelId) {
      const got = checksumFrom(uart);
      const differs = running.checksum && got ? got !== running.checksum : modelIdFrom(uart) !== running.modelId;
      if (differs) {
        failRunning(`보드에 올라온 모델(${modelIdFrom(uart) || "없음"} ${got})이 선택한 모델과 다릅니다.`, "deploy_failed");
        return;
      }
    }
    finishRunning(uart);
    return;
  }
  if (event.messageType === "BoriException") {
    // 다른 명령의 실패는 내 것이 아니다. requestId 가 없으면(읽지 못한 메시지 등) 지금 명령의 실패로 본다.
    if (body.requestId && body.requestId !== running.requestId) return;
    failRunning(friendlyError(body), body.code);
    return;
  }
  if (event.messageType === "disconnect") {
    failRunning("파이와 연결이 끊겼습니다. 다시 연결되면 한 번 더 눌러 주세요.");
    return;
  }
  if (event.direction === "sys" && event.messageType === "note") {
    failRunning(event.summary || "명령을 보내지 못했습니다.");
  }
}

const ERROR_TITLES = {
  UNKNOWN_PORT: "파이가 이 보드를 찾지 못했습니다",
  PORT_CLOSED: "보드 연결이 닫혀 있습니다",
  OVERSIZE: "파일이 너무 큽니다",
  INVALID_COMMAND: "파이가 명령을 읽지 못했습니다",
  DOWNLOAD_FAILED: "파이가 파일을 받지 못했습니다",
  HASH_MISMATCH: "파이가 받은 파일이 보낸 파일과 다릅니다",
  BOARD_NOT_SUPPORTED: "아직 지원하지 않는 보드입니다",
  INVALID_PACKAGE: "모델 파일이 올바르지 않습니다",
  UNSUPPORTED_FORMAT: "이 보드에 올릴 수 없는 형식입니다",
  MODEL_OVERSIZE: "모델이 너무 큽니다",
  FIRMWARE_MISMATCH: "보드 펌웨어와 맞지 않는 모델입니다",
  BOARD_SILENT: "보드가 응답하지 않습니다",
  ESPTOOL_MISSING: "파이에 플래시 도구(esptool)가 없습니다",
  FLASH_FAILED: "보드에 쓰지 못했습니다",
  FLASH_TIMEOUT: "보드에 쓰는 시간이 너무 오래 걸렸습니다",
  BOOT_CHECK_FAILED: "쓴 뒤 보드가 정상 부팅하지 않았습니다",
  MODEL_LOAD_FAILED: "보드가 모델을 불러오지 못했습니다",
  UART_FAILED: "보드가 명령에 응답하지 않았습니다",
  MODEL_NOT_LOADED: "보드에 올라간 모델이 없습니다",
  NO_EVAL_SAMPLES: "이 모델에는 정확도를 잴 평가 샘플이 없습니다",
  INVOKE_FAILED: "보드가 추론에 실패했습니다",
  DEPLOY_FAILED: "모델을 올리지 못했습니다",
  // 아래 소문자 코드는 오류를 report 로 올리던 예전 L2 용이다.
  invalid_package: "모델 파일이 올바르지 않습니다",
  unsupported_format: "이 보드에 올릴 수 없는 형식입니다",
  oversize: "모델이 너무 큽니다",
  firmware_mismatch: "보드 펌웨어와 맞지 않는 모델입니다",
  board_silent: "보드가 응답하지 않습니다",
  esptool_missing: "파이에 플래시 도구(esptool)가 없습니다",
  flash_failed: "보드에 쓰지 못했습니다",
  flash_timeout: "보드에 쓰는 시간이 너무 오래 걸렸습니다",
  boot_check_failed: "쓴 뒤 보드가 정상 부팅하지 않았습니다",
  model_load_failed: "보드가 모델을 불러오지 못했습니다",
  uart_failed: "보드가 명령에 응답하지 않았습니다",
  deploy_failed: "모델을 올리지 못했습니다",
};

// BoriException 본문이나 예전 L2 의 오류 report(uart) 를 받는다. 둘 다 code 와 message 를 쓴다.
function friendlyError(error) {
  const title = ERROR_TITLES[error.code] || `파이에서 오류가 났습니다 (${error.code || "코드 없음"})`;
  return error.message ? `${title}. ${error.message}` : title;
}

function showDeployError(text, sticky) {
  deployError.hidden = false;
  deployError.textContent = text;
  deployError.dataset.sticky = sticky ? "1" : "0";
}

function clearDeployError() {
  deployError.hidden = true;
  deployError.textContent = "";
  deployError.dataset.sticky = "0";
}

/* ───────────── 결과 요약 / 기록 ───────────── */

function loadHistory() {
  try {
    const raw = JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]");
    if (!Array.isArray(raw)) return [];
    return raw.map((run) => (run.modelId ? run : { ...run, modelId: LEGACY_MODEL_ID }));
  } catch {
    return [];
  }
}

function saveHistory() {
  try {
    localStorage.setItem(HISTORY_KEY, JSON.stringify(state.history.slice(-HISTORY_MAX)));
  } catch {
    /* 저장이 막혀도 화면은 동작한다 */
  }
}

function toMs(us) {
  return typeof us === "number" ? us / 1000 : null;
}

function percent(value) {
  if (typeof value !== "number") return null;
  return value <= 1 ? value * 100 : value;
}

function modelFrom(uart) {
  if (!uart) return "";
  const model = uart.model;
  if (typeof model === "string") return model;
  if (model && typeof model === "object") return model.name || model.id || model.model_id || model.label || "";
  return "";
}

function modelIdFrom(uart) {
  if (!uart) return "";
  const model = uart.model;
  if (typeof model === "string") return model;
  if (model && typeof model === "object" && model.loaded !== false) return model.id || model.model_id || "";
  return "";
}

function checksumFrom(uart) {
  const model = uart && uart.model;
  if (!model || typeof model !== "object" || model.loaded === false || typeof model.checksum !== "string") return "";
  return model.checksum.toLowerCase();
}

function listModels() {
  return (state.meta && state.meta.models) || [];
}

function modelByKey(key) {
  return listModels().find((model) => model.key === key) || null;
}

// 보드가 알려 준 모델에 맞는 목록 항목. 사용자 모델이 기본 모델과 같은 id 를 쓸 수 있어 체크섬을 먼저 본다.
function modelFor(id, checksum) {
  const models = listModels();
  return (
    (checksum && models.find((model) => (model.checksum || "").toLowerCase() === checksum)) ||
    models.find((model) => model.id === id && model.source === "catalog") ||
    models.find((model) => model.id === id) ||
    null
  );
}

function modelTitle(id, checksum) {
  const model = modelFor(id, checksum);
  return model ? model.name : id;
}

// 쓰기 전에 막힌 실패. 이때는 보드의 모델이 그대로다.
const DEPLOY_REFUSED_BEFORE_WRITE = new Set([
  "invalid_package",
  "unsupported_format",
  "oversize",
  "firmware_mismatch",
  "board_silent",
  "esptool_missing",
  "UNKNOWN_PORT",
  "PORT_CLOSED",
  "OVERSIZE",
  "INVALID_COMMAND",
  "DOWNLOAD_FAILED",
  "HASH_MISMATCH",
  "BOARD_NOT_SUPPORTED",
  "INVALID_PACKAGE",
  "UNSUPPORTED_FORMAT",
  "MODEL_OVERSIZE",
  "FIRMWARE_MISMATCH",
  "BOARD_SILENT",
  "ESPTOOL_MISSING",
]);

// 이 보드에 지금 올라가 있다고 마지막으로 확인된 모델. 보드 확인·모델 올리기·정확도 평가 결과에서 읽는다.
// unknown: 쓰다가 실패해 지금 무엇이 올라가 있는지 모름. loadError: 보드가 모델을 불러오지 못함.
function currentModel(key = state.selectedKey) {
  const runs = boardRuns(key);
  for (let i = runs.length - 1; i >= 0; i -= 1) {
    const run = runs[i];
    if (run.cmd === "d" && !run.ok) {
      if (DEPLOY_REFUSED_BEFORE_WRITE.has(run.errorCode)) continue;
      return { id: "", checksum: "", unknown: true, loadError: /^model_load_failed$/i.test(run.errorCode || "") ? "model_load_failed" : "" };
    }
    if (!run.ok || !run.uart || !["m", "d", "a"].includes(run.cmd)) continue;
    const model = run.uart.model;
    if (model && typeof model === "object" && model.loaded === false) {
      return { id: "", checksum: "", unknown: false, loadError: model.load_error || "not_loaded" };
    }
    const id = modelIdFrom(run.uart);
    if (!id) continue;
    let checksum = checksumFrom(run.uart);
    for (let j = i - 1; j >= 0 && !checksum; j -= 1) {
      if (runs[j].ok && modelIdFrom(runs[j].uart) === id) checksum = checksumFrom(runs[j].uart);
      if (runs[j].cmd === "d") break;
    }
    return { id, checksum, unknown: false, loadError: "" };
  }
  return { id: "", checksum: "", unknown: false, loadError: "" };
}

function currentModelId(key = state.selectedKey) {
  return currentModel(key).id;
}

function isLoaded(model, current) {
  if (!current.id) return false;
  if (current.checksum && model.checksum) return current.checksum === model.checksum.toLowerCase();
  return current.id === model.id;
}

function metricsFrom(cmd, uart) {
  const metrics = { latencyMs: null, accuracyPct: null };
  if (!uart) return metrics;
  if (cmd === "i") metrics.latencyMs = toMs(uart.latency_us);
  if (cmd === "b") metrics.latencyMs = toMs(uart.avg_us);
  if (cmd === "a") {
    metrics.latencyMs = toMs(uart.avg_us);
    metrics.accuracyPct = percent(uart.accuracy);
  }
  return metrics;
}

function summaryFrom(cmd, uart) {
  const metrics = metricsFrom(cmd, uart);
  const ms = metrics.latencyMs == null ? "—" : `${metrics.latencyMs.toFixed(1)} ms`;
  if (cmd === "m" || cmd === "d") {
    const model = uart.model && typeof uart.model === "object" ? uart.model : {};
    if (model.loaded === false) return model.load_error ? `모델 없음 (${model.load_error})` : "올라간 모델 없음";
    return modelTitle(modelIdFrom(uart), checksumFrom(uart)) || "보드 응답 정상";
  }
  if (cmd === "i") return `${predictionText(uart)} · ${ms}`;
  if (cmd === "b") return `${typeof uart.fps === "number" ? uart.fps.toFixed(2) : "—"} fps · 평균 ${ms}`;
  if (cmd === "a") return `정확도 ${metrics.accuracyPct == null ? "—" : metrics.accuracyPct.toFixed(1)}% · 평균 ${ms}`;
  return "";
}

function recordRun({ running, ok, summary, uart, errorCode }) {
  const run = {
    id: `run-${Date.now()}`,
    at: new Date().toISOString(),
    cmd: running.cmd,
    key: running.key,
    modelId: (ok && (running.cmd === "m" || running.cmd === "d") && modelIdFrom(uart)) || currentModelId(running.key),
    errorCode: ok ? "" : errorCode || "",
    ok,
    summary: ok ? summaryFrom(running.cmd, uart) : summary,
    metrics: ok ? metricsFrom(running.cmd, uart) : { latencyMs: null, accuracyPct: null },
    uart: ok ? uart : null,
    tookMs: Date.now() - running.startedAt,
  };
  state.history.push(run);
  if (state.history.length > HISTORY_MAX) state.history.shift();
  state.viewId = run.id;
  saveHistory();
  renderAll();
}

// 기록·그래프·결과는 지금 선택한 보드 것만 보여 준다.
function viewRuns() {
  return boardRuns(state.selectedKey);
}

function currentView() {
  const runs = viewRuns();
  if (state.viewId) return runs.find((run) => run.id === state.viewId) || null;
  return runs.length ? runs[runs.length - 1] : null;
}

// 그래프는 지금 올라간 모델로 돌린 실행만 모은다. 모델이 바뀌면 속도 단위가 달라져 섞으면 의미가 없다.
function chartRuns() {
  const id = currentModelId();
  return id ? viewRuns().filter((run) => run.modelId === id) : viewRuns();
}

function renderModel() {
  const current = currentModel();
  if (!state.selectedKey) {
    modelName.textContent = "보드를 먼저 선택하세요";
  } else if (current.id) {
    modelName.textContent = modelTitle(current.id, current.checksum);
  } else if (current.loadError) {
    modelName.textContent = "올라간 모델 없음 · 보드가 마지막 모델을 불러오지 못했습니다";
  } else if (current.unknown) {
    modelName.textContent = "알 수 없음 · 올리기가 중간에 실패했습니다. 보드 확인을 눌러 주세요";
  } else {
    modelName.textContent = "보드 확인 또는 모델 올리기 후 표시됩니다";
  }
  modelName.classList.toggle("placeholder", !current.id);
  modelName.title = current.id ? `${current.id} ${current.checksum}` : "";
}

function formatSize(bytes) {
  if (typeof bytes !== "number") return "—";
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function shapeText(tensor) {
  return tensor && Array.isArray(tensor.shape) ? `${tensor.shape.join("×")} ${tensor.dtype || ""}`.trim() : "—";
}

function deployEta(model) {
  return 8 + Math.ceil(model.sizeBytes / (90 * 1024));
}

function renderPicker() {
  const models = listModels();
  const picked = modelByKey(state.modelPick);
  modelPicker.replaceChildren(
    el("span", { class: "picker-text" }, [
      el("small", {}, [picked ? "선택한 모델" : `모델 ${models.length}개 중에서 고르기`]),
      el("strong", {}, [picked ? picked.name : "눌러서 모델 목록 열기"]),
    ]),
    el("i", { "aria-hidden": "true" }, [state.modelOpen ? "▴" : "▾"]),
  );
  modelPicker.setAttribute("aria-expanded", state.modelOpen ? "true" : "false");
  modelPicker.disabled = !!state.running;
  modelsEl.hidden = !state.modelOpen;
}

function setModelOpen(open) {
  state.modelOpen = open;
  renderPicker();
}

function renderModels() {
  modelsEl.replaceChildren();
  renderPicker();
  const models = listModels();
  if (models.length === 0) {
    modelsEl.append(el("p", { class: "empty" }, [state.meta ? "mock 서버에 모델 목록이 없습니다. 저장소의 models/ 폴더를 확인하세요." : "모델 목록을 불러오는 중…"]));
    return;
  }
  const current = currentModel();
  const builtIn = models.filter((model) => model.source === "catalog");
  const mine = models.filter((model) => model.source !== "catalog");
  modelsEl.append(modelGrid(builtIn, current));
  if (mine.length) {
    modelsEl.append(el("p", { class: "model-group" }, [`내가 추가한 모델 ${mine.length}개`]), modelGrid(mine, current));
  }
}

function modelGrid(models, current) {
  const grid = el("div", { class: "models" });
  for (const model of models) {
    const card = el("button", { class: "model", type: "button" });
    card.setAttribute("aria-pressed", model.key === state.modelPick ? "true" : "false");
    card.disabled = !!state.running;
    const head = el("div", { class: "model-head" }, [el("strong", {}, [model.name])]);
    if (isLoaded(model, current)) head.append(el("span", { class: "badge ok" }, ["올라가 있음"]));
    card.append(head);
    const tags = el("div", { class: "tags" });
    if (model.source === "github") tags.append(el("span", { class: "tag source" }, ["GitHub"]));
    if (model.source === "upload") tags.append(el("span", { class: "tag source" }, ["파일"]));
    tags.append(el("span", { class: "tag" }, [TASK_LABELS[model.task] || model.task]), el("span", { class: "tag" }, [formatSize(model.sizeBytes)]));
    if (!model.commercialUse) tags.append(el("span", { class: "tag warn" }, ["비상업"]));
    card.append(tags);
    const ref = model.reference || {};
    const parts = [];
    if (ref.latencyMs != null) parts.push(ref.latencyMs >= 1 ? `${ref.latencyMs.toFixed(0)} ms` : `${ref.latencyMs.toFixed(2)} ms`);
    if (ref.accuracy != null) parts.push(`정확도 ${(ref.accuracy * 100).toFixed(1)}%`);
    if (parts.length) card.append(el("span", { class: "model-ref" }, [`보드 실측 ${parts.join(" · ")}`]));
    else if (model.source !== "catalog") card.append(el("span", { class: "model-ref" }, [`${model.id} · ${clock(model.addedAt)} 추가`]));
    card.addEventListener("click", () => {
      if (state.running) return;
      state.modelPick = model.key;
      state.modelOpen = false;
      clearDeployError();
      renderModels();
      renderModelDetail();
    });
    grid.append(card);
  }
  return grid;
}

function sourceLine(model) {
  if (model.source === "github") {
    const link = el("a", { href: model.sourceUrl, target: "_blank", rel: "noreferrer" }, [model.label || model.sourceUrl]);
    return el("p", { class: "model-source" }, ["GitHub · ", link]);
  }
  return el("p", { class: "model-source" }, [`파일 · ${model.fileName || "이름 없음"} · ${clock(model.addedAt)} 추가`]);
}

async function removeModel(model) {
  if (state.running || !window.confirm(`${model.name} 을(를) 목록에서 뺄까요? 보드에 이미 올라간 모델은 그대로입니다.`)) return;
  try {
    const res = await fetch(`/api/models/${encodeURIComponent(model.key)}`, { method: "DELETE" });
    if (!res.ok) throw new Error((await res.json()).error || `HTTP ${res.status}`);
    if (state.modelPick === model.key) state.modelPick = "";
  } catch (error) {
    showDeployError(`목록에서 빼지 못했습니다. ${error.message}`, false);
  }
}

/* ───────────── 내 모델 추가 (파일 / GitHub) ───────────── */

function setAddStatus(text, tone) {
  addStatus.hidden = !text;
  addStatus.textContent = text || "";
  addStatus.className = `add-status ${tone || ""}`;
}

function setAdding(busy) {
  drop.classList.toggle("busy", busy);
  uploadFile.disabled = busy;
  githubUrl.disabled = busy;
  githubSubmit.disabled = busy;
  for (const button of githubChoices.querySelectorAll("button")) button.disabled = busy;
}

function modelAdded({ model, duplicate }) {
  if (state.meta && !modelByKey(model.key)) state.meta.models = [...listModels(), model];
  state.modelPick = model.key;
  state.modelOpen = false;
  githubChoices.hidden = true;
  githubChoices.replaceChildren();
  setAddStatus(
    duplicate
      ? `이미 목록에 있는 모델이라 그 모델을 골라 두었습니다: ${model.name}`
      : `추가했습니다: ${model.name} (${model.id}, ${formatSize(model.sizeBytes)}). 위에서 보드에 올리세요.`,
    "ok",
  );
  clearDeployError();
  renderModels();
  renderModelDetail();
  modelDetail.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

async function postJson(url, options) {
  const res = await fetch(url, options);
  let body = {};
  try {
    body = await res.json();
  } catch {
    /* 본문 없는 오류 */
  }
  if (!res.ok) throw new Error(body.error || `mock 서버가 ${res.status} 로 응답했습니다.`);
  return body;
}

async function uploadPackage(file) {
  if (!file || drop.classList.contains("busy")) return;
  const max = (state.meta && state.meta.packageMaxBytes) || 2 * 1024 * 1024;
  if (file.size > max) {
    setAddStatus(`${file.name} 은(는) ${formatSize(file.size)} 라서 보드 모델 칸(${formatSize(max)})에 들어가지 않습니다.`, "bad");
    return;
  }
  setAdding(true);
  setAddStatus(`${file.name} 확인 중…`, "busy");
  try {
    modelAdded(
      await postJson(`/api/models/upload?name=${encodeURIComponent(file.name)}`, {
        method: "POST",
        headers: { "content-type": "application/octet-stream" },
        body: file,
      }),
    );
  } catch (error) {
    setAddStatus(`올리지 못했습니다. ${error.message}`, "bad");
  } finally {
    setAdding(false);
    uploadFile.value = "";
  }
}

async function importGithub(url, chosenPath) {
  if (!url || drop.classList.contains("busy")) return;
  setAdding(true);
  setAddStatus(chosenPath ? `${chosenPath} 받는 중…` : "GitHub에서 모델 패키지를 찾는 중…", "busy");
  try {
    const body = await postJson("/api/models/github", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ url, path: chosenPath || undefined }),
    });
    if (body.choices) showGithubChoices(url, body);
    else modelAdded(body);
  } catch (error) {
    setAddStatus(`가져오지 못했습니다. ${error.message}`, "bad");
  } finally {
    setAdding(false);
  }
}

function showGithubChoices(url, { choices, repo, branch }) {
  setAddStatus("");
  githubChoices.hidden = false;
  githubChoices.replaceChildren(el("p", {}, [`${repo} (${branch}) 안에 모델 패키지 후보가 ${choices.length}개 있습니다. 올릴 것을 고르세요.`]));
  for (const choice of choices) {
    const button = el("button", { class: "choice", type: "button" }, [el("code", {}, [choice.path]), el("span", {}, [formatSize(choice.size)])]);
    button.addEventListener("click", () => importGithub(url, choice.path));
    githubChoices.append(button);
  }
}

modelPicker.addEventListener("click", () => setModelOpen(!state.modelOpen));

addToggle.addEventListener("click", () => {
  state.addOpen = !state.addOpen;
  addBody.hidden = !state.addOpen;
  addToggle.setAttribute("aria-expanded", state.addOpen ? "true" : "false");
  addToggle.classList.toggle("open", state.addOpen);
});

uploadFile.addEventListener("change", () => uploadPackage(uploadFile.files[0]));

for (const name of ["dragenter", "dragover"]) {
  drop.addEventListener(name, (event) => {
    event.preventDefault();
    drop.classList.add("over");
  });
}
for (const name of ["dragleave", "drop"]) {
  drop.addEventListener(name, () => drop.classList.remove("over"));
}
drop.addEventListener("drop", (event) => {
  event.preventDefault();
  uploadPackage(event.dataTransfer.files[0]);
});

githubForm.addEventListener("submit", (event) => {
  event.preventDefault();
  githubChoices.hidden = true;
  importGithub(githubUrl.value.trim());
});

function renderModelDetail() {
  modelDetail.replaceChildren();
  const model = modelByKey(state.modelPick);
  if (!model) {
    modelDetail.append(el("p", { class: "empty" }, ["위에서 모델을 고르면 설명과 올리기 버튼이 나타납니다."]));
    return;
  }
  const running = state.running && state.running.cmd === "d" ? state.running : null;
  const current = currentModel();
  const loaded = current.id;
  const board = selectedBoard();
  const ready = boardReady(board);
  const mine = model.source !== "catalog";
  modelDetail.append(el("p", { class: "model-desc" }, [model.description]));
  if (mine) modelDetail.append(sourceLine(model));
  const grid = el("div", { class: "stats compact" });
  grid.append(stat("입력", shapeText(model.input)), stat("출력", shapeText(model.output)), stat("크기", formatSize(model.sizeBytes)), stat("체크섬", model.checksum || "—"));
  if (mine) {
    grid.append(stat("model_id", model.id), stat("평가 샘플", model.evalSamples ? `${model.evalSamples}개` : "없음", model.hasDemo ? "데모 입력 있음" : "데모 입력 없음"));
  }
  modelDetail.append(grid);
  if (!model.commercialUse) {
    modelDetail.append(el("p", { class: "model-note" }, ["비상업(CC BY-NC-SA) 데이터로 만든 모델입니다. 수업·시연용으로만 쓰세요."]));
  }
  if (mine) {
    modelDetail.append(
      el("p", { class: "model-note" }, [
        "직접 추가한 모델은 검수 없이 그대로 올라갑니다. 지원하지 않는 연산이나 메모리 초과면 보드가 불러오지 못하고 그 이유를 알려 줍니다.",
        model.evalSamples ? "" : " 패키지에 평가 샘플이 없어 정확도 평가는 할 수 없습니다.",
      ]),
    );
  }
  const same = isLoaded(model, current);
  const button = el("button", { class: `send ${running ? "running" : ""}`, type: "button" });
  button.disabled = !ready || !!state.running;
  if (running) {
    button.append(el("span", { class: "spinner small" }), `보드에 올리는 중… ${elapsedSeconds(running)}초`);
  } else {
    button.textContent = same ? "이미 올라가 있음 · 다시 확인하기" : "이 모델을 보드에 올리기";
  }
  modelDetail.append(button);
  let note = "";
  if (!ready) note = state.selectedKey ? "보드가 연결되어 있어야 올릴 수 있습니다." : "먼저 위에서 보드를 선택하세요.";
  else if (same) note = "같은 모델이라 플래시에 다시 쓰지 않고 보드 상태만 확인합니다.";
  else if (loaded) note = `보드의 모델 칸은 하나라서 지금 올라간 ${modelTitle(loaded, current.checksum)} 위에 덮어씁니다. 약 ${deployEta(model)}초 걸립니다.`;
  else note = `약 ${deployEta(model)}초 걸립니다.`;
  modelDetail.append(el("p", { class: "model-note" }, [note]));
  button.addEventListener("click", () => runDeploy(model.key));
  if (mine) {
    const remove = el("button", { class: "link-btn danger", type: "button" }, ["목록에서 빼기"]);
    remove.disabled = !!state.running;
    remove.addEventListener("click", () => removeModel(model));
    modelDetail.append(remove);
  }
}

/* ───────────── 결과 카드 ───────────── */

function stat(label, value, sub, tone) {
  return el("div", { class: `stat ${tone || ""}` }, [
    el("span", { class: "stat-label" }, [label]),
    el("strong", { class: "stat-value" }, [value]),
    sub ? el("span", { class: "stat-sub" }, [sub]) : "",
  ]);
}

function memoryBar(memory) {
  if (!memory || typeof memory.heap_total !== "number" || typeof memory.heap_free !== "number" || memory.heap_total <= 0) return null;
  const used = Math.max(0, Math.min(100, (1 - memory.heap_free / memory.heap_total) * 100));
  const fill = el("i");
  fill.style.width = `${used.toFixed(1)}%`;
  return el("div", { class: "memory" }, [
    el("div", { class: "memory-head" }, [
      el("span", {}, ["메모리 사용"]),
      el("strong", {}, [`${used.toFixed(0)}%`]),
    ]),
    el("div", { class: "memory-bar" }, [fill]),
    el("span", { class: "stat-sub" }, [`${formatBytes(memory.heap_total - memory.heap_free)} / ${formatBytes(memory.heap_total)}`]),
  ]);
}

function formatBytes(value) {
  if (typeof value !== "number") return "—";
  if (value >= 1024 * 1024) return `${(value / 1024 / 1024).toFixed(1)} MB`;
  if (value >= 1024) return `${(value / 1024).toFixed(0)} KB`;
  return `${value} B`;
}

function renderResult() {
  resultEl.replaceChildren();
  const running = state.running;
  if (running) {
    const action = ACTION_BY_CMD[running.cmd];
    resultEl.append(
      el("div", { class: "working" }, [
        el("div", { class: "spinner large" }),
        el("strong", {}, [`${action.title} 중…`]),
        el("p", {}, [`ESP32가 계산하고 있습니다. ${elapsedSeconds(running)}초 경과 (${action.eta} 걸립니다)`]),
      ]),
    );
    return;
  }
  const run = currentView();
  if (!run) {
    resultEl.append(
      el("div", { class: "result-empty" }, [
        el("strong", {}, [state.selectedKey ? "이 보드에서 실행한 작업이 아직 없습니다" : "보드를 먼저 선택하세요"]),
        el("p", {}, [state.selectedKey ? "작업을 골라 실행하면 보드가 계산한 결과가 여기에 나타납니다." : "보드를 선택하고 작업을 실행하면 결과가 여기에 나타납니다."]),
      ]),
    );
    return;
  }
  const action = ACTION_BY_CMD[run.cmd];
  const head = el("div", { class: "result-head" }, [
    el("strong", {}, [action.title]),
    el("span", { class: `badge ${run.ok ? "ok" : "bad"}` }, [run.ok ? "완료" : "실패"]),
    el("span", { class: "result-board" }, [run.key.split("|")[0]]),
    el("time", {}, [`${clock(run.at)} · ${(run.tookMs / 1000).toFixed(1)}초`]),
  ]);
  resultEl.append(head);
  if (!run.ok) {
    resultEl.append(
      el("div", { class: "result-fail" }, [
        el("strong", {}, ["실행하지 못했습니다"]),
        el("p", {}, [run.summary]),
        el("p", { class: "hint" }, ["보드 연결과 파이 상태를 확인한 뒤 다시 시도해 주세요."]),
      ]),
    );
    return;
  }
  resultEl.append(resultBody(run));
}

function numbersText(values) {
  return values.map((value) => (typeof value === "number" ? Number(value.toFixed(4)) : String(value))).join(", ");
}

// 모델마다 추론 결과 모양이 다르다: 분류는 label/pred, 회귀는 output 숫자.
function predictionText(uart) {
  if (!uart) return "결과";
  if (uart.task === "regression" || (uart.pred == null && Array.isArray(uart.output))) {
    return Array.isArray(uart.output) && uart.output.length ? numbersText(uart.output.slice(0, 4)) : "—";
  }
  if (uart.label) return `“${uart.label}”`;
  return uart.pred != null ? `클래스 ${uart.pred}` : "결과";
}

function resultBody(run) {
  const uart = run.uart || {};
  const box = el("div", { class: "result-body flash" });
  if (run.cmd === "m" || run.cmd === "d") {
    const id = modelIdFrom(uart);
    const loadedInfo = uart.model && typeof uart.model === "object" ? uart.model : {};
    box.append(
      el("div", { class: "hero" }, [
        el("span", { class: "hero-label" }, [run.cmd === "d" ? "보드에 올라간 모델" : "올라간 모델"]),
        el("strong", { class: "hero-value small" }, [id ? modelTitle(id, checksumFrom(uart)) : "올라간 모델 없음"]),
        id ? el("span", { class: "hero-sub" }, [id]) : "",
        !id && loadedInfo.load_error ? el("span", { class: "hero-sub" }, [`보드가 모델을 불러오지 못했습니다 (${loadedInfo.load_error})`]) : "",
      ]),
    );
    const grid = el("div", { class: "stats" });
    if (typeof loadedInfo.size_bytes === "number") grid.append(stat("모델 크기", formatSize(loadedInfo.size_bytes)));
    if (loadedInfo.checksum) grid.append(stat("체크섬", String(loadedInfo.checksum)));
    const board = uart.board && typeof uart.board === "object" ? uart.board : {};
    const boardName = board.name || board.chip || board.model || "ESP32";
    grid.append(stat("보드", String(boardName)));
    if (uart.firmware_id) grid.append(stat("펌웨어", String(uart.firmware_id)));
    if (Array.isArray(uart.supported_models)) grid.append(stat("지원 모델", `${uart.supported_models.length}개`));
    if (typeof uart.registered_ops === "number") grid.append(stat("연산자", `${uart.registered_ops}개`));
    if (typeof uart.baud === "number") grid.append(stat("통신 속도", `${uart.baud} bps`));
    box.append(grid);
    const memory = memoryBar(uart.memory);
    if (memory) box.append(memory);
    return box;
  }
  if (run.cmd === "i") {
    const regression = uart.task === "regression";
    const score = regression ? null : percent(uart.score);
    box.append(
      el("div", { class: "hero" }, [
        el("span", { class: "hero-label" }, [regression ? "보드가 계산한 값" : "보드가 내린 판정"]),
        el("strong", { class: "hero-value" }, [predictionText(uart)]),
        score == null ? "" : el("span", { class: "hero-sub" }, [`확신도 ${score.toFixed(1)}%`]),
      ]),
    );
    const grid = el("div", { class: "stats" });
    const ms = toMs(uart.latency_us);
    grid.append(stat("추론 시간", ms == null ? "—" : `${ms.toFixed(1)} ms`, ms ? `초당 약 ${(1000 / ms).toFixed(1)}회` : ""));
    if (uart.correct === true) grid.append(stat("채점", "정답", "", "good"));
    else if (uart.correct === false) grid.append(stat("채점", "오답", uart.expected != null ? `정답은 ${formatFieldValue(uart.expected)}` : "", "bad"));
    if (typeof uart.abs_err === "number") grid.append(stat("정답과의 차이", uart.abs_err.toFixed(4), Array.isArray(uart.expected) ? `정답 ${numbersText(uart.expected.slice(0, 4))}` : ""));
    if (uart.input) grid.append(stat("입력", String(uart.input)));
    box.append(grid);
    const memory = memoryBar(uart.memory);
    if (memory) box.append(memory);
    return box;
  }
  if (run.cmd === "b") {
    box.append(
      el("div", { class: "hero" }, [
        el("span", { class: "hero-label" }, ["초당 추론 횟수"]),
        el("strong", { class: "hero-value" }, [typeof uart.fps === "number" ? `${uart.fps.toFixed(2)} fps` : "—"]),
      ]),
    );
    const grid = el("div", { class: "stats" });
    const avg = toMs(uart.avg_us);
    grid.append(stat("평균", avg == null ? "—" : `${avg.toFixed(1)} ms`));
    grid.append(stat("최소", toMs(uart.min_us) == null ? "—" : `${toMs(uart.min_us).toFixed(1)} ms`));
    grid.append(stat("최대", toMs(uart.max_us) == null ? "—" : `${toMs(uart.max_us).toFixed(1)} ms`));
    if (typeof uart.iterations === "number") grid.append(stat("반복", `${uart.iterations}회`));
    box.append(grid);
    const memory = memoryBar(uart.memory);
    if (memory) box.append(memory);
    return box;
  }
  const accuracy = percent(uart.accuracy);
  box.append(
    el("div", { class: "hero" }, [
      el("span", { class: "hero-label" }, ["정확도"]),
      el("strong", { class: "hero-value" }, [accuracy == null ? "—" : `${accuracy.toFixed(1)}%`]),
      typeof uart.correct === "number" && typeof uart.labeled === "number"
        ? el("span", { class: "hero-sub" }, [`${uart.labeled}개 중 ${uart.correct}개 정답`])
        : "",
    ]),
  );
  const grid = el("div", { class: "stats" });
  const avg = toMs(uart.avg_us);
  grid.append(stat("평균 추론 시간", avg == null ? "—" : `${avg.toFixed(1)} ms`));
  if (typeof uart.samples === "number") grid.append(stat("샘플 수", `${uart.samples}개`));
  if (typeof uart.wall_ms === "number") grid.append(stat("걸린 시간", `${(uart.wall_ms / 1000).toFixed(1)}초`));
  if (typeof uart.invoke_errors === "number") grid.append(stat("추론 오류", `${uart.invoke_errors}건`, "", uart.invoke_errors ? "bad" : ""));
  if (modelIdFrom(uart)) grid.append(stat("모델", modelTitle(modelIdFrom(uart)), "", "wide"));
  box.append(grid);
  const memory = memoryBar(uart.memory);
  if (memory) box.append(memory);
  return box;
}

/* ───────────── 추이 그래프 / 기록 ───────────── */

function renderHistory() {
  historyEl.replaceChildren();
  const runs = viewRuns();
  if (!runs.length) {
    historyEl.append(el("p", { class: "empty" }, [state.selectedKey ? "이 보드의 실행 기록이 아직 없습니다." : "보드를 선택하면 그 보드의 실행 기록이 보입니다."]));
    return;
  }
  const list = el("ul", { class: "history-list" });
  for (const run of [...runs].reverse()) {
    const item = el("li", {});
    const button = el("button", { class: "history-row", type: "button" });
    button.setAttribute("aria-pressed", currentView() && currentView().id === run.id ? "true" : "false");
    button.append(
      el("time", {}, [clock(run.at)]),
      el("strong", {}, [ACTION_BY_CMD[run.cmd].title]),
      el("span", { class: "history-summary" }, [run.summary]),
      el("span", { class: `badge ${run.ok ? "ok" : "bad"}` }, [run.ok ? "완료" : "실패"]),
    );
    button.addEventListener("click", () => {
      if (state.running) return;
      state.viewId = run.id;
      renderResult();
      renderHistory();
    });
    item.append(button);
    list.append(item);
  }
  historyEl.append(list);
}

function renderCharts() {
  const runs = chartRuns();
  const current = currentModel();
  chartModel.textContent = current.id ? `${modelTitle(current.id, current.checksum)} 기준` : "";
  const points = runs
    .filter((run) => run.ok && run.metrics && run.metrics.latencyMs != null)
    .map((run) => ({ y: run.metrics.latencyMs, cmd: run.cmd, at: run.at }));
  drawChart(chartLatency, points, { unit: "ms", min: 0, empty: "추론·속도 측정·정확도 평가를 실행하면 그려집니다." });
  const accuracy = runs
    .filter((run) => run.ok && run.metrics && run.metrics.accuracyPct != null)
    .map((run) => ({ y: run.metrics.accuracyPct, cmd: run.cmd, at: run.at }));
  drawChart(chartAccuracy, accuracy, { unit: "%", min: 0, max: 100, empty: "정확도 평가를 실행하면 그려집니다." });
}

const SVG_NS = "http://www.w3.org/2000/svg";

function svg(tag, attrs) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, String(value));
  return node;
}

function drawChart(container, points, options) {
  container.replaceChildren();
  if (!points.length) {
    container.append(el("p", { class: "chart-empty" }, [options.empty]));
    return;
  }
  const width = 360;
  const height = 150;
  const pad = { left: 36, right: 12, top: 18, bottom: 22 };
  const values = points.map((point) => point.y);
  const min = options.min != null ? options.min : Math.min(...values);
  const max = options.max != null ? options.max : Math.max(...values) * 1.3 || 1;
  const x = (index) => (points.length === 1 ? (pad.left + width - pad.right) / 2 : pad.left + (index * (width - pad.left - pad.right)) / (points.length - 1));
  const y = (value) => pad.top + (1 - (value - min) / (max - min || 1)) * (height - pad.top - pad.bottom);
  const chart = svg("svg", { viewBox: `0 0 ${width} ${height}`, role: "img", class: "chart-svg" });
  for (const tickValue of [min, (min + max) / 2, max]) {
    const line = svg("line", { x1: pad.left, x2: width - pad.right, y1: y(tickValue), y2: y(tickValue), class: "grid-line" });
    const label = svg("text", { x: pad.left - 6, y: y(tickValue) + 3, class: "axis", "text-anchor": "end" });
    label.textContent = tickValue >= 100 ? tickValue.toFixed(0) : tickValue.toFixed(tickValue % 1 ? 1 : 0);
    chart.append(line, label);
  }
  if (points.length > 1) {
    chart.append(svg("polyline", { points: points.map((point, index) => `${x(index)},${y(point.y)}`).join(" "), class: "trend" }));
  }
  points.forEach((point, index) => {
    const dot = svg("circle", { cx: x(index), cy: y(point.y), r: index === points.length - 1 ? 4.5 : 3, class: `dot dot-${point.cmd}` });
    chart.append(dot);
    if (index === points.length - 1 || points.length <= 6) {
      const text = svg("text", { x: x(index), y: y(point.y) - 8, class: "point-label", "text-anchor": "middle" });
      text.textContent = `${point.y >= 100 ? point.y.toFixed(0) : point.y.toFixed(1)}${options.unit}`;
      chart.append(text);
    }
  });
  container.append(chart);
  const legend = el("div", { class: "legend" });
  const used = new Set(points.map((point) => point.cmd));
  for (const action of ACTIONS) {
    if (used.has(action.cmd)) legend.append(el("span", {}, [el("i", { class: `swatch dot-${action.cmd}` }), action.title]));
  }
  container.append(legend);
}

document.querySelector("#clear-history").addEventListener("click", () => {
  if (state.running) return;
  if (!state.selectedKey) return;
  state.history = state.history.filter((run) => run.key !== state.selectedKey);
  state.viewId = "";
  saveHistory();
  renderAll();
});

/* ───────────── 단계 표시 ───────────── */

function renderSteps() {
  const okRuns = viewRuns().filter((run) => run.ok);
  const done = {
    board: boardReady(selectedBoard()),
    model: !!currentModelId(),
    run: okRuns.some((run) => run.cmd === "i"),
    perf: okRuns.some((run) => run.cmd === "b" || run.cmd === "a"),
  };
  let currentSet = false;
  for (const item of document.querySelectorAll("#steps li")) {
    const key = item.dataset.step;
    const isDone = done[key];
    item.classList.toggle("done", isDone);
    const isCurrent = !isDone && !currentSet;
    if (isCurrent) currentSet = true;
    item.classList.toggle("current", isCurrent);
  }
}

/* ───────────── 개발자 보기 ───────────── */

devToggle.addEventListener("click", () => {
  const open = devPanel.hidden;
  devPanel.hidden = !open;
  devToggle.setAttribute("aria-expanded", open ? "true" : "false");
  devToggle.textContent = open ? "개발자 보기 닫기" : "개발자 보기";
  document.body.classList.toggle("dev-open", open);
  if (open) log.scrollTop = log.scrollHeight;
});

log.addEventListener("scroll", () => {
  state.stick = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
});

document.querySelector("#clear-log").addEventListener("click", () => {
  if (socket.readyState === 1) socket.send(JSON.stringify({ op: "clear" }));
});

function renderAddresses() {
  addresses.replaceChildren();
  for (const url of (state.meta && state.meta.wsUrls) || []) {
    const copy = el("button", { class: "link-btn", type: "button" }, ["복사"]);
    copy.addEventListener("click", async () => {
      await navigator.clipboard.writeText(url);
      copy.textContent = "복사됨";
      setTimeout(() => {
        copy.textContent = "복사";
      }, 1200);
    });
    addresses.append(el("p", { class: "address" }, [el("code", {}, [url]), copy]));
  }
}

function clearLog() {
  state.seen.clear();
  log.replaceChildren(el("p", { class: "empty" }, ["파이가 붙으면 메시지가 여기에 쌓입니다."]));
}

function renderLivePanel() {
  if (state.connections.length === 0) {
    livePanel.className = "live-panel empty";
    livePanel.replaceChildren(el("p", { class: "empty" }, ["연결된 파이가 없습니다."]));
    return;
  }
  livePanel.className = "live-panel";
  const root = el("div", { class: "live-root" });
  for (const conn of state.connections) {
    const block = el("section", { class: "live-pi" });
    block.append(el("h3", { class: "live-pi-title" }, [conn.piSerial || conn.remote || "파이"]));
    const head = el("div", { class: "field-grid" });
    appendLiveField(head, `conn:${conn.id}:remote`, "remote", conn.remote);
    appendLiveField(head, `conn:${conn.id}:piSerial`, "piSerial", conn.piSerial);
    block.append(head);
    if (!conn.ports.length) block.append(el("p", { class: "pi-meta" }, ["꽂힌 포트 없음"]));
    for (const port of conn.ports) {
      const portBox = el("div", { class: "live-port" });
      portBox.append(el("p", { class: "live-port-head" }, ["L3 · initConnect"]));
      const grid = el("div", { class: "field-grid" });
      const base = `conn:${conn.id}:port:${port.usbSlot}`;
      appendLiveField(grid, `${base}:usbSlot`, "usbSlot", port.usbSlot);
      appendLiveField(grid, `${base}:serialCode`, "serialCode", port.serialCode);
      appendLiveField(grid, `${base}:online`, "online", port.online ? "online" : "offline", port.online);
      const report = conn.reports && conn.reports[port.usbSlot];
      if (report) {
        for (const [key, label] of METRIC_LABELS) {
          if (report[key] != null) appendLiveField(grid, `${base}:m:${key}`, label, formatMetric(key, report[key]));
        }
        const uart = report.uart;
        if (uart && typeof uart === "object") {
          if (uart.type != null) appendLiveField(grid, `${base}:uart:type`, "uart.type", uart.type);
          if (uart.latency_us != null) appendLiveField(grid, `${base}:uart:lat`, "latency_us", uart.latency_us);
          if (uart.accuracy != null) appendLiveField(grid, `${base}:uart:acc`, "accuracy", uart.accuracy);
          if (uart.fps != null) appendLiveField(grid, `${base}:uart:fps`, "bench.fps", uart.fps);
        }
      }
      portBox.append(grid);
      block.append(portBox);
    }
    root.append(block);
  }
  livePanel.replaceChildren(root);
}

function appendLiveField(grid, key, label, rawValue, onlineFlag) {
  const display = rawValue == null || rawValue === "" ? "—" : String(rawValue);
  const dt = el("p", { class: "field-label" }, [label]);
  const dd = el("p", { class: "field-value" });
  if (onlineFlag === true) dd.classList.add("bool-on");
  if (onlineFlag === false) dd.classList.add("bool-off");
  const prev = state.liveValues[key];
  if (prev !== undefined && prev !== display) {
    dd.classList.add("changed");
    window.setTimeout(() => dd.classList.remove("changed"), 1200);
  }
  state.liveValues[key] = display;
  dd.textContent = display;
  grid.append(dt, dd);
}

function formatMetric(key, value) {
  if (key === "fps" && typeof value === "number") return value.toFixed(2);
  if (key === "errorRate" && typeof value === "number") return `${value.toFixed(2)}%`;
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : value.toFixed(2);
  return String(value);
}

function eventFieldRows(messageType, body) {
  if (!body || typeof body !== "object") return [];
  if (messageType === "initConnect") {
    const rows = [["piSerial", body.piSerial]];
    const ports = Array.isArray(body.ports) ? body.ports : [];
    for (let i = 0; i < ports.length; i += 1) {
      const port = ports[i] || {};
      rows.push([`ports[${i}].usbSlot`, port.usbSlot]);
      rows.push([`ports[${i}].serialCode`, port.serialCode]);
      rows.push([`ports[${i}].online`, port.online]);
    }
    return rows;
  }
  if (messageType === "report") {
    const rows = [
      ["piSerial", body.piSerial],
      ["requestId", body.requestId],
      ["usbSlot", body.usbSlot],
      ["serialCode", body.serialCode],
    ];
    const payload = body.payload || {};
    for (const [key] of METRIC_LABELS) {
      if (payload[key] != null) rows.push([`payload.${key}`, payload[key]]);
    }
    if (payload.uart && typeof payload.uart === "object") {
      const uart = payload.uart;
      for (const key of ["type", "code", "latency_us", "accuracy", "fps", "task"]) {
        if (uart[key] != null) rows.push([`payload.uart.${key}`, uart[key]]);
      }
      if (modelIdFrom(uart)) rows.push(["payload.uart.model", modelIdFrom(uart)]);
    }
    return rows;
  }
  if (messageType === "BoriException") {
    return [
      ["piSerial", body.piSerial],
      ["requestId", body.requestId],
      ["code", body.code],
      ["message", body.message],
      ["usbSlot", body.usbSlot],
    ];
  }
  if (messageType === "command") {
    const payload = body.payload || {};
    return [
      ["requestId", body.requestId],
      ["serialCode", body.serialCode],
      ["usbSlot", body.usbSlot],
      ["artifactUrl", payload.artifactUrl],
      ["size", payload.size],
      ["exec", payload.exec],
    ];
  }
  if (messageType === "download" && body) {
    return [
      ["path", body.path],
      ["size", body.size],
      ["sha256", body.sha256],
    ];
  }
  return Object.entries(body).map(([key, value]) => [key, value]);
}

function appendFieldGrid(parent, rows) {
  const grid = el("div", { class: "field-grid event-fields" });
  for (const [label, value] of rows) {
    grid.append(el("p", { class: "field-label" }, [label]), el("p", { class: "field-value" }, [formatFieldValue(value)]));
  }
  parent.append(grid);
}

function formatFieldValue(value) {
  if (value == null) return "—";
  if (typeof value === "boolean") return value ? "true" : "false";
  if (typeof value === "object") return JSON.stringify(value);
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : value.toFixed(4);
  return String(value);
}

function directionLabel(direction) {
  if (direction === "in") return "PI";
  if (direction === "out") return "OUT";
  return "NOTE";
}

function appendEvent(event, live) {
  if (!event || state.seen.has(event.id)) return;
  state.seen.add(event.id);
  const empty = log.querySelector(".empty");
  if (empty) empty.remove();
  const row = el("article", { class: `event ${live ? "flash-new" : ""} ${event.direction || "sys"}` });
  row.append(el("time", { datetime: event.at }, [clock(event.at)]));
  row.append(el("span", { class: "dir" }, [directionLabel(event.direction)]));
  const kind = el("div", { class: "kind" });
  kind.append(el("strong", {}, [event.messageType || "note"]));
  if (event.summary) kind.append(el("p", {}, [event.summary]));
  if (event.body !== undefined) {
    const rows = eventFieldRows(event.messageType, event.body);
    if (rows.length) appendFieldGrid(kind, rows);
    const details = el("details");
    details.append(el("summary", {}, ["원본 JSON"]));
    details.append(el("pre", {}, [JSON.stringify(event.body, null, 2)]));
    kind.append(details);
  }
  row.append(kind);
  log.append(row);
  if (state.stick) log.scrollTop = log.scrollHeight;
  if (live) {
    handleLiveEvent(event);
    if (event.messageType === "initConnect" || event.messageType === "report") renderLivePanel();
  }
}

/* ───────────── 공통 ───────────── */

function clock(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (value) => String(value).padStart(2, "0");
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

function el(tag, attrs, children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (key === "class") node.className = value;
    else node.setAttribute(key, value);
  }
  for (const child of children || []) {
    if (child !== "" && child != null) node.append(child);
  }
  return node;
}

function renderAll() {
  ensureSelection();
  renderPill();
  renderBanner();
  renderSteps();
  renderBoards();
  renderModel();
  renderModels();
  renderModelDetail();
  renderActions();
  renderResult();
  renderCharts();
  renderHistory();
  renderLivePanel();
}

log.append(el("p", { class: "empty" }, ["파이가 붙으면 메시지가 여기에 쌓입니다."]));
renderAll();
