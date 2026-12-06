# Bori L1 ↔ L2 WebSocket 규격 (최신)

- 기준일: 2026-12-01
- L1(스프링): `Bori_1Layer_Server` `develop` 55c616d, `docs/protocol/l1-l2-websocket.md`
- L2(릴레이 파이): `Bori_2Layer_Server` `main`, `app/api/ws/relay_session.py`
- 두 문서가 다르면 **L1 저장소 문서가 기준**이다. 이 문서는 그 내용에 L2 구현의 세부(실패 코드, 시간, 한도)를 합쳐 한곳에서 볼 수 있게 한 것이다.
- 예전 규격(`initConnect`/`command`/`report`/`BoriException`)은 폐기됐다. `docs/api.md`, `docs/l1-l2-ws-contract.md` 는 기록용이다.

```
L1 스프링 ──(WebSocket 하나, 파이가 먼저 접속)── L2 릴레이 파이 ──(USB UART)── L3 MCU 보드 (ESP32, STM32)
```

지원 보드는 **ESP32**와 **STM32**(ST-LINK 가 보드에 달린 6종)다. 보드별 모델 칸과 패키지 형식은 L1 규격 §6 표를 따른다. JETSON·SBC 는 L2 가 `install` 실패로 보고한다.

---

## 1. 연결

```
ws(s)://<L1 호스트>/ws/l2
Authorization: Bearer <파이 토큰>
```

| 항목 | 내용 |
|---|---|
| 접속 방향 | L2 가 먼저 접속한다 |
| 토큰 | 관리자가 파이마다 발급한다. 틀리면 L1 이 핸드셰이크를 `401` 로 거절한다 |
| 첫 메시지 | L2 는 접속 직후 `hello` 를 보낸다. L1 은 `hello` 전의 다른 메시지를 무시한다 |
| 생존 확인 | L2 가 `hello_ack.pingIntervalSec`(10초)마다 `ping`, L1 이 `pong`. WebSocket ping 프레임이 아니라 일반 메시지다 |
| 재접속 | 끊기면 1·2·4·8·16·30초 간격. `hello_ack` 를 받으면 1초로 돌아간다 |
| 중복 접속 | 같은 토큰으로 새로 접속하면 L1 이 이전 연결을 닫는다 |

### close code (L1 이 닫을 때)

| code | 이유 |
|---|---|
| `4001 replaced` | 같은 파이가 새로 연결함 |
| `4002 hello timeout` | 접속 후 10초 안에 `hello` 없음 |
| `4003 no message for 30s` | 30초 동안 아무 메시지 없음 |
| `4004 pi mismatch` | `hello.piSerial` 이 토큰의 파이와 다름 |

### L2 설정 (`.env`)

| 키 | 뜻 |
|---|---|
| `SPRING_WS_URL` | 위 주소 |
| `SPRING_WS_TOKEN` | 파이 토큰 |
| `PI_SERIAL_CODE` | 스프링에 등록된 시리얼이 파이의 실제 시리얼과 다를 때만 넣는다 |
| `SPRING_PROTOCOL` | `relay`(기본, 이 규격) / `legacy`(가짜 L1 용 예전 규격) |

---

## 2. 프레임 형식

### 텍스트 프레임: JSON 봉투

```json
{
  "type": "deploy",
  "id": "9b2f6c1e-1a3d-4c7e-9f00-2b6f1d1f8a10",
  "replyTo": null,
  "ts": "2026-12-01T12:00:00.123Z",
  "data": { }
}
```

| 필드 | 설명 |
|---|---|
| `type` | 메시지 종류 (3장) |
| `id` | 보낸 쪽이 만든 UUID |
| `replyTo` | 답일 때 원래 메시지의 `id`, 아니면 `null` |
| `ts` | 보낸 시각. UTC ISO-8601, 밀리초 |
| `data` | 종류별 내용 |

- 필드 이름은 camelCase.
- 모르는 `type` 에는 `error`(`UNKNOWN_TYPE`)로 답하고 연결은 유지한다.
- 모르는 필드는 무시한다.

### 바이너리 프레임: 파일 조각 (L1 → L2 만)

```
[ 16바이트: transferId (UUID 바이너리) ][ 4바이트: seq (big-endian uint32, 0부터) ][ 내용 ]
```

- 조각 크기는 `file_begin.chunkSize`(256KiB).
- **프레임 하나는 1MiB 이하**여야 한다. 넘으면 L2 쪽 연결이 끊긴다.

---

## 3. 메시지 목록

### L2 → L1

| type | 언제 | 답 |
|---|---|---|
| `hello` | 접속 직후 1회 | `hello_ack` |
| `ping` | 10초마다 | `pong` |
| `board_attached` | 보드를 꽂았을 때 | 없음 |
| `board_detached` | 보드를 뽑았을 때 | 없음 |
| `file_ack` | 파일을 다 받고 검증했을 때 | 없음 |
| `deploy_progress` | 배포 단계가 바뀔 때 | 없음 |
| `metric` | 실행 중 주기적으로 | 없음 |
| `serial_log` | 실행 중 추론마다 | 없음 |
| `session_ended` | 세션이 끝났을 때 | 없음 |
| `error` | 받은 메시지를 처리할 수 없을 때 | 없음 |

### L1 → L2

| type | 언제 | 답 |
|---|---|---|
| `hello_ack` | `hello` 를 받았을 때 | 없음 |
| `pong` | `ping` 을 받았을 때 | 없음 |
| `deploy` | 학생이 배포를 눌렀을 때 | `deploy_progress` 들 (거절이면 `error`) |
| `file_begin` / 조각 / `file_end` | 모델 파일 전송 | `file_ack` |
| `stop` | 학생 종료, 유휴 15분, 관리자 강제 종료 | `session_ended` |
| `error` | L2 가 보낸 메시지가 잘못됐을 때 | 없음 |

---

## 4. 메시지 상세

### 4.1 `hello` (L2 → L1)

```json
{
  "agentVersion": "0.2.0",
  "piSerial": "10000000a1b2c3d4",
  "boards": [
    { "serialCode": "5CD2000899", "usbSlot": "usb-1a86_USB_Single_Serial_5CD2000899-if00",
      "info": { "boardId": "esp32", "chip": "ESP32", "firmwareId": "tflm_runtime",
                "modelFormat": "BTF1", "modelRegionBytes": 2097152 } }
  ],
  "runningSessions": [
    { "sessionId": 1042, "serialCode": "5CD2000899" }
  ]
}
```

| 필드 | 내용 |
|---|---|
| `piSerial` | 토큰의 파이와 다르면 L1 이 `error`(`PI_MISMATCH`)를 보내고 닫는다 |
| `boards` | 지금 꽂혀 있는 보드 전체. 파이 하나에 최대 5개 |
| `boards[].serialCode` | USB 장치 이름의 마지막 토막 |
| `boards[].usbSlot` | USB 장치 이름 전체 (255자 이하) |
| `boards[].info` | 선택. L2 가 보드에 `m` 으로 물어 알아낸 사양. 아직 못 물었거나 보드가 답하지 않으면 없다 (아래 표) |
| `runningSessions` | 실행 중이거나 배포 중인 세션. `stop` 을 받고 정리 중인 세션은 뺀다 |

`info` 항목 (모두 선택):

| 항목 | 뜻 | 실기 값 |
|---|---|---|
| `boardId` | 펌웨어가 알려 준 보드 이름. ESP32 는 보내 주지 않아 L2 가 `esp32` 로 채운다 | `esp32`, `stm32f469i_disco`, `nucleo_f103rb` |
| `chip` | 칩 | `ESP32`, `STM32F469NI`, `STM32F103RB` |
| `firmwareId` | 보드 펌웨어 | `tflm_runtime`, `mlp` |
| `modelFormat` | 그 펌웨어가 읽는 패키지 | `BTF1`, `MLP1` |
| `modelRegionBytes` | 모델 칸 크기. 보드가 안 알려 주면 L2 가 아는 값 | `2097152`, `1572864`, `16384` |

L1 이 하는 일:
1. `boards` 에 있고 DB 에 등록된 보드를 온라인으로 바꾼다. `info` 가 있으면 저장한다 (관리자 보드 목록의 `reported`).
2. 이 파이에 등록돼 있는데 `boards` 에 없는 보드를 오프라인으로 바꾼다.
3. DB 에 없는 시리얼은 `hello_ack.unknownBoards` 로 돌려준다. **보드 등록은 관리자 화면에서만 한다.**
4. `runningSessions` 대조: DB 에서 이미 끝난 세션이면 `stop` 을 보내고, DB 에선 진행 중인데 L2 가 안 보냈으면 그 세션을 `failed` 로 끝낸다.

### 4.2 `hello_ack` (L1 → L2)

```json
{ "piId": 1, "pingIntervalSec": 10, "metricIntervalMs": 1000, "unknownBoards": ["ABX00031-0921"] }
```

L2 는 이걸 받기 전에는 `hello` 말고 아무것도 보내지 않는다. 받으면 `pingIntervalSec`, `metricIntervalMs` 를 그대로 쓴다.

### 4.3 `ping` / `pong`

`data` 는 `{}`. `pong.replyTo` 는 `ping.id`.

### 4.4 `board_attached` / `board_detached` (L2 → L1)

```json
{ "serialCode": "5CD2000899", "usbSlot": "usb-1a86_USB_Single_Serial_5CD2000899-if00" }
```
```json
{ "serialCode": "5CD2000899", "reason": "unplugged" }
```

- L2 는 1초마다 USB 를 살핀다.
- 보드가 꽂히면 L2 는 그 보드에 사양(`m`)을 한 번 묻고, 알게 되면 `board_attached` 를 `info` 와 함께 **한 번 더** 보낸다 (`hello` 직후에도 같다). 세션이 그 보드를 쓰는 동안에는 묻지 않는다. 답이 없으면 30초 뒤 다시 묻는다. 보드가 뽑히면 사양을 잊는다.
- `reason` 은 지금 `unplugged` 만 보낸다. (`no_response` 는 규격에 있지만 L2 가 감지하지 않는다.)
- 실행 중인 보드가 뽑히면 `board_detached` 다음에 `session_ended`(`failed`)도 간다.

### 4.5 `deploy` (L1 → L2)

```json
{
  "sessionId": 1042,
  "serialCode": "5CD2000899",
  "boardType": "mcu",
  "model": {
    "source": "verified",
    "name": "person_detection_int8",
    "format": "tflite-micro",
    "path": "models/person_detection_int8",
    "transferId": "3f0c8a5e-7b1d-4b2a-8e6f-0d9c1a2b3c4d"
  }
}
```

| 필드 | L2 가 쓰는가 | 내용 |
|---|---|---|
| `sessionId` | 쓴다 | 정수 |
| `serialCode` | 쓴다 | 대상 보드 |
| `model.transferId` | 쓴다 | 바로 뒤에 오는 파일 전송의 id |
| `model.path` | 쓴다 | `bori.yaml` 이 있는 폴더. zip 최상위 폴더 기준, `""` 이면 최상위 |
| `boardType`, `model.source`, `model.name`, `model.format` | 안 쓴다 | 보내도 무시한다 |

거절할 때 L2 의 답 (`replyTo` = `deploy.id`):

| 상황 | `error.code` |
|---|---|
| `sessionId`, `serialCode`, `model.transferId` 가 없거나 형이 다름 | `INVALID_PAYLOAD` |
| 그 보드가 지금 꽂혀 있지 않음 | `BOARD_NOT_FOUND` |
| 그 보드에서 다른 세션이 돌고 있음 | `BOARD_BUSY` |

앞 세션이 `stop` 을 받고 정리 중이면 `BOARD_BUSY` 로 거절하지 않고 받아 두었다가, 앞 세션이 끝난 뒤 설치한다.

### 4.6 `file_begin` / 조각 / `file_end` (L1 → L2)

```json
{
  "transferId": "3f0c8a5e-7b1d-4b2a-8e6f-0d9c1a2b3c4d",
  "fileName": "model.zip",
  "sizeBytes": 38123520,
  "sha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
  "chunkSize": 262144,
  "chunkCount": 146
}
```
```json
{ "transferId": "3f0c8a5e-7b1d-4b2a-8e6f-0d9c1a2b3c4d" }
```

- 파일은 GitHub 저장소 전체를 묶은 zip 하나다 (6장).
- 조각은 `seq` 0 부터 순서대로 와야 한다.
- 같은 `transferId` 로 `file_begin` 을 다시 보내면 처음부터 다시 받는다.
- 전체 크기 한도는 100MB.

### 4.7 `file_ack` (L2 → L1)

```json
{ "transferId": "3f0c8a5e-...", "ok": true }
```
```json
{ "transferId": "3f0c8a5e-...", "ok": false, "error": "SHA256_MISMATCH" }
```

| `error` | 뜻 |
|---|---|
| `SHA256_MISMATCH` | 받은 내용의 해시가 다름 |
| `SIZE_MISMATCH` | 받은 크기가 `sizeBytes` 와 다름 |
| `MISSING_CHUNK` | 조각이 빠졌거나 순서가 틀림, 또는 모르는 `transferId` |
| `DISK_FULL` | 100MB 한도 초과 |

`ok: false` 면 L1 은 한 번만 다시 보낸다. 또 실패하면 세션을 `failed` 로 끝낸다.

### 4.8 `deploy_progress` (L2 → L1)

```json
{ "sessionId": 1042, "step": "install", "state": "done", "message": null }
```

`file_ack ok` 뒤에 이 순서로 간다.

```
transfer done → install started → install done → run started → run done
```

| step | L2 가 하는 일 | 걸리는 시간 |
|---|---|---|
| `transfer` | 파일 수신·검증. 보통 `done` 만 보낸다 | 파일 크기에 따름 |
| `install` | zip 에서 모델 패키지를 꺼내 검증 → 보드 펌웨어 확인 → 모델 칸에 쓰기 → 재부팅 후 체크섬 확인 | 5~21초 (3KB~1.3MB), 한도 약 4분 |
| `run` | 추론 한 번으로 모델이 도는지 확인 | 1초 이내 |

- `state`: `started` · `done` · `failed`.
- 보드에 이미 같은 모델이 있으면 쓰지 않아 `install` 이 바로 끝난다.
- 쓰는 도중에는 `stop` 이 와도 쓰기를 마친 뒤에 끝낸다.
- 그래서 설치 중에 끝낸 세션 바로 뒤의 세션은 앞의 쓰기가 끝날 때까지 기다린다. 이때 L2 는 `transfer` `started` 에 `message: "보드가 이전 작업을 마무리하는 중입니다."` 를 담아 보낸다 (실기에서 최대 약 40초). L1 은 그 단계가 `done` 이 되면 안내를 지운다.
- `run done` 을 받으면 L1 은 세션을 "실행 중"으로 본다.

실패하면 두 메시지가 이어서 간다.

```json
{ "sessionId": 1042, "step": "install", "state": "failed", "message": "모델 패키지가 아닙니다. (INVALID_PACKAGE)" }
```
```json
{ "sessionId": 1042, "reason": "failed", "summary": { "inferenceCount": 0, "avgFps": null, "avgAccuracyPct": null }, "error": "모델 패키지가 아닙니다. (INVALID_PACKAGE)" }
```

`message` 는 `"<이유> (<코드>)"` 모양이고 화면에 그대로 보여 주면 된다.

| step | 코드 | 뜻 |
|---|---|---|
| install | `INVALID_PACKAGE` | `bori.yaml` 없음, `firmware` 항목 없음, 파일 없음, BTF1 아님, 손상 |
| install | `UNSUPPORTED_FORMAT` | MLP1 패키지 |
| install | `MODEL_OVERSIZE` | 모델 칸(2MB)보다 큼 |
| install | `FIRMWARE_MISMATCH` | 보드 펌웨어가 `tflm_runtime` 이 아님 |
| install | `BOARD_SILENT` | 보드가 응답하지 않음 |
| install | `ESPTOOL_MISSING` | 파이에 쓰기 도구가 없음 |
| install | `FLASH_FAILED` / `FLASH_TIMEOUT` | 쓰기 실패 / 4분 초과 |
| install | `BOOT_CHECK_FAILED` | 쓴 뒤 보드가 그 모델로 올라오지 않음 |
| install | `MODEL_LOAD_FAILED` | 보드가 모델을 불러오지 못함 (지원하지 않는 연산, 메모리 부족 등) |
| install | `DEPLOY_FAILED` | 그 밖의 오류 |
| install | `BOARD_NOT_SUPPORTED` | 모델 칸 위치를 모르는 STM32 보드, 브리지 보드 |
| install | (코드 없음) | L2 에 어댑터가 없는 기종 (Jetson, SBC) |
| run | `MODEL_NOT_LOADED` / `INVOKE_FAILED` / `UART_FAILED` | 추론 실패 |

### 4.9 `metric` (L2 → L1)

```json
{
  "sessionId": 1042,
  "samples": [
    {
      "t": "2026-12-01T12:00:01.000Z",
      "fps": 6.482,
      "latencyMs": 154.274,
      "accuracyPct": 92.22,
      "memPct": 60.75,
      "cpuPct": null,
      "tempC": null,
      "powerW": null
    }
  ]
}
```

| 필드 | ESP32 에서의 값 |
|---|---|
| `t` | 잰 시각 |
| `fps` | `1,000,000 / 추론 시간(µs)`. 추론 한 번의 역수라 작은 모델은 만 단위를 넘는다 |
| `latencyMs` | 추론 한 번에 걸린 시간 |
| `accuracyPct` | `run done` 직후 한 번 잰 값. 첫 샘플만 `null` 이고 이후 세션 내내 같다. 평가 샘플이 없는 모델이면 계속 `null` |
| `memPct` | 보드 힙 사용률 |
| `cpuPct`, `tempC`, `powerW` | 항상 `null` |

`run done` 뒤의 순서:

1. 첫 `metric` 1개 (`accuracyPct: null`)
2. `serial_log` `"정확도를 재는 중입니다…"`
3. 정확도 평가 1회. **이 동안 `metric` 이 오지 않는다** (모델에 따라 1초 미만~약 30초)
4. `serial_log` `"정확도: 92.22 %"` 또는 `"정확도: 잴 수 없는 모델"`
5. 이후 `metricIntervalMs` 마다 추론 1회 → `metric` 1개 + `serial_log` 1줄

- 실제 간격은 `metricIntervalMs` + 추론 시간이다.
- 끊긴 동안의 샘플은 최대 60개까지 모아 다음 `metric` 하나에 담는다.
- 추론이 연속 3번 실패하면 `session_ended`(`failed`)로 끝낸다.

### 4.10 `serial_log` (L2 → L1)

```json
{ "sessionId": 1042, "lines": ["infer #12 · 154.274 ms · yes 0.996094"] }
```

L1 은 저장하지 않고 화면에 전달만 한다.

### 4.11 `stop` (L1 → L2)

```json
{ "sessionId": 1042, "reason": "idle" }
```

- `reason`: `normal`(학생 종료) · `idle`(15분 유휴) · `forced`(관리자 강제 종료) · `failed`(L1 쪽 실패로 정리)
- L1 은 `stop` 을 보내자마자 DB 세션을 끝낸다. L2 의 답을 기다리지 않는다.
- ESP32 는 모델 칸이 하나라 보드에서 모델을 지우지 않는다. 다음 배포가 덮어쓴다.
- 모르는 `sessionId` 면 L2 는 `error`(`SESSION_NOT_FOUND`, `replyTo` = `stop.id`)로 답한다.

### 4.12 `session_ended` (L2 → L1)

```json
{
  "sessionId": 1042,
  "reason": "normal",
  "summary": { "inferenceCount": 530, "avgFps": 6.49, "avgAccuracyPct": 92.22 },
  "error": null
}
```

| 상황 | `reason` | `error` |
|---|---|---|
| `stop` 에 대한 답 | 받은 `reason` 그대로 | `null` |
| 설치·실행 실패 | `failed` | `"<이유> (<코드>)"` |
| 실행 중 보드가 뽑힘 | `failed` | `"보드가 뽑혔습니다."` |

- `summary` 는 항상 들어간다. 잰 것이 없으면 `inferenceCount: 0`, 나머지는 `null`.
- 보드와 하던 일이 끝난 뒤에 간다. 정확도 평가 중이면 최대 약 30초, 모델을 쓰는 중이면 쓰기가 끝날 때까지 늦는다.
- 파일을 받는 중에 `stop` 이 오면 곧바로 간다.

### 4.13 `error` (양방향)

```json
{ "code": "BOARD_BUSY", "message": "board 5CD2000899 is running session 1040" }
```

답이면 `replyTo` 에 원래 메시지의 `id` 를 넣는다.

| code | 의미 | 보내는 쪽 |
|---|---|---|
| `UNKNOWN_TYPE` | 모르는 `type` | 양쪽 |
| `INVALID_PAYLOAD` | JSON 이 아님, 필수 필드 없음, 형이 틀림 | 양쪽 |
| `PI_MISMATCH` | 토큰과 `piSerial` 이 다름 | L1 |
| `BOARD_NOT_FOUND` | 그 파이에 없는 보드 | L2 |
| `BOARD_BUSY` | 보드에서 다른 세션이 실행 중 | L2 |
| `SESSION_NOT_FOUND` | 모르는 `sessionId` | 양쪽 |

---

## 5. 흐름

### 접속

```
L2                            L1
 │── WS 접속 (Bearer 토큰) ───▶│ 토큰 검증
 │── hello ───────────────────▶│ 보드 온라인 갱신, 세션 대조
 │◀────────────────── hello_ack│
 │── ping (10초마다) ─────────▶│
 │◀─────────────────────── pong│
```

### 배포와 실행

```
학생       L1                                L2                       ESP32
 │─ 배포 ─▶│ GitHub zip 받기·크기 검증         │                          │
 │         │── deploy ──────────────────────▶│ 보드 확인                 │
 │         │── file_begin, 조각들, file_end ─▶│ 크기·sha256 검증          │
 │         │◀────────────────── file_ack ok ─│                          │
 │         │◀── deploy_progress transfer done│                          │
 │         │◀── deploy_progress install started                         │
 │         │                                 │ bori.yaml → BTF1 검증     │
 │         │                                 │══ 모델 칸에 쓰기 ════════▶│ 재부팅
 │         │◀── deploy_progress install done │◀─ 체크섬 확인 ───────────│
 │         │◀── deploy_progress run started  │── 추론 1회 ─────────────▶│
 │         │◀── deploy_progress run done     │◀─ 결과 ─────────────────│
 │◀ 실행 중 │◀── metric (첫 샘플)             │                          │
 │         │                                 │── 정확도 평가 ──────────▶│ (최대 ~30초)
 │         │◀── metric + serial_log (주기)   │── 추론 반복 ────────────▶│
 │◀ 지표 ── │                                 │                          │
```

### 종료

```
학생/관리자/유휴 타이머    L1                   L2
        │── 종료 ───────▶│ DB 세션 종료
                         │── stop ───────────▶│ 하던 측정을 마치고 멈춤
                         │◀── session_ended ──│
                         │ 통계 갱신
```

### 끊김

| 대상 | 끊긴 동안 | 다시 붙으면 |
|---|---|---|
| 세션 | 파이에서 계속 돈다 | `hello.runningSessions` 에 담긴다 |
| `deploy_progress`, `file_ack`, `session_ended` | 최대 50개까지 들고 있는다 | `hello_ack` 직후에 보낸다 |
| `metric` | 세션마다 최대 60개를 모은다 | 다음 `metric` 하나에 담아 보낸다 |
| `serial_log`, `board_attached`, `board_detached` | 버린다 | `hello` 가 전체 상태를 다시 알린다 |

- L1 은 끊긴 뒤 60초 동안 세션을 기다린다. 그 안에 `runningSessions` 에 없으면 `failed` 로 끝낸다.
- **L2 프로세스가 재시작되면 세션을 잊는다.** `runningSessions` 가 비어서 가고 L1 이 그 세션을 `failed` 로 끝낸다.

---

## 6. 모델 저장소 규칙

| 링크 모양 | L1 이 받는 것 | `deploy.model.path` |
|---|---|---|
| `https://github.com/{owner}/{repo}` | 기본 브랜치 zip | `""` |
| `https://github.com/{owner}/{repo}/tree/{ref}/{폴더}` | `{ref}` zip (저장소 전체) | `"{폴더}"` |

- 공개 저장소만 지원한다.
- 링크가 가리키는 위치에 `bori.yaml` 이 있어야 한다. L1 은 파일이 있는지만 보고 내용은 L2 가 읽는다.

```yaml
# ESP32
format: tflite-micro
firmware: default_model.bin   # BTF1 모델 패키지
```

L2 가 `bori.yaml` 을 읽는 규칙:

- 한 줄에 `키: 값` 하나인 평평한 형식만 읽는다.
- `firmware` 를 쓰고, 없으면 `model` 을 쓴다. 경로는 `bori.yaml` 이 있는 폴더 기준이다.
- 파일은 저장소 안에 있어야 하고 2MB 이하여야 한다.
- `firmware` 는 펌웨어 이미지가 아니라 **BTF1 모델 패키지**다. L2 는 검증을 거쳐 보드의 모델 칸(`0x200000`, 2MB)에만 쓴다. 펌웨어 자체는 바꾸지 않는다.

검증 모델 예: `https://github.com/Team-Bori/Bori_ESP32/tree/main/models/person_detection_int8`

---

## 7. 검증 상태 (2026-12-06)

| 구간 | 실제 스프링 + 실제 보드 | 가짜 스프링 테스트 |
|---|---|---|
| 토큰 접속, `hello` → `hello_ack`, `ping`, 재접속 | 확인 | 통과 |
| `deploy` ~ `session_ended` | 확인 (로컬에 띄운 L1 `develop`, STM32F469·NUCLEO-F103RB, 세션 1~15) | 통과 |
| 설치 중 종료, 파이 재시작, 동시 접속, 맞지 않는 모델 | 확인 (`/qa` 2026-12-06) | 통과 |
| 학생 GitHub 링크 업로드 (성공, `bori.yaml` 없음, 없는 저장소·브랜치, 폴더 크기 초과) | 확인 (ESP32, STM32F469) | — |
| 대기열 (N/2, 가득 참, 차례 알림, 끼어들기 거절, 대기 취소) | 확인 (L1 + STM32F469, 학생 계정 4개) | — |
| 보드 사양 `info`, 이전 쓰기 기다림 안내 | 확인 (ESP32·F469·F103 사양이 L1 에 저장됨) | 통과 |
| 15분 유휴 자동 종료 (`stop` `idle` → `session_ended` `idle`) | 확인 (F469, RUNNING 후 15.2분에 `IDLE`, 보드 바로 비워짐) | 통과 |

- 실제 `Bori_ESP32` zip 에서 `path` 로 모델을 꺼내는 것은 맥에서 확인했다.
- 4.8 의 소요 시간은 예전 규격으로 실제 보드에 모델을 쓸 때 잰 값이다.
- L2 단위 테스트는 183개가 통과한다.
- ESP32 는 12월 6일 로컬 L1 로 GitHub 링크 업로드 배포까지 확인했다 (46 fps, 정확도 99.5%).
- 로컬 L1 은 `Team-Bori/Bori_1Layer_Server` 의 `demo` 브랜치다. `info`, 늦은 진행 메시지 무시, 폴더 크기 판별은 그 브랜치에만 있고 `develop` 에는 아직 없다.
