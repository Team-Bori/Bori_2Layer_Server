# L1(Spring Boot) ↔ L2(라즈베리파이) WebSocket 규약

> **폐기된 규격입니다 (2026-11-30).** 실제 스프링(L1)은 이 문서의 `command`/`report` 규약을 쓰지 않습니다.
> 기준은 L1 저장소의 [`docs/protocol/l1-l2-websocket.md`](https://github.com/Team-Bori/Bori_1Layer_Server/blob/develop/docs/protocol/l1-l2-websocket.md)이고, L2 구현은 `app/api/ws/relay_session.py`입니다.
> 이 문서는 `mock/layer1`(가짜 L1, `SPRING_PROTOCOL=legacy`)이 쓰는 예전 규격의 기록으로만 남겨 둡니다.

스프링(L1)과 라즈베리파이 중계 서버(L2) 사이의 WebSocket 통신 규약이다.
L1 개발자가 이 문서만 읽고 서버 쪽 엔드포인트를 구현할 수 있도록, 메시지 형식뿐 아니라 **L2가 실제로 어떻게 동작하는지**(순서, 시간, 실패했을 때 오는 답)까지 적는다.

- 필드명·코드의 기준은 `docs/api.md`다. 이 문서는 그 내용을 L1 관점에서 풀어 쓴 것이고, 둘이 다르면 `docs/api.md`가 맞다.
- "현재 구현"이라고 적힌 내용은 L2 코드(`app/api/ws/`, `app/service/`, `app/board/`)를 읽고 확인한 동작이다.
- L2 쪽에서 정해서 이미 구현한 것과 아직 정하지 못한 것은 [11장](#11-합의가-필요한-항목)에 나눠 적었다.

## 목차

1. [한눈에 보기](#1-한눈에-보기)
2. [연결](#2-연결)
3. [공통 규칙](#3-공통-규칙)
4. [initConnect](#4-initconnect-파이--스프링)
5. [command](#5-command-스프링--파이)
6. [BoriException](#6-boriexception-파이--스프링)
7. [report](#7-report-파이--스프링)
8. [처리 순서와 시간](#8-처리-순서와-시간)
9. [command의 답이 오지 않는 경우](#9-command의-답이-오지-않는-경우)
10. [Spring Boot 구현 안내](#10-spring-boot-구현-안내)
11. [합의가 필요한 항목](#11-합의가-필요한-항목)

---

## 1. 한눈에 보기

```
L1 Spring ──(WebSocket, 파이가 먼저 접속)── L2 Raspberry Pi ──(USB UART)── L3 보드
```

| 메시지 | 방향 | 언제 |
|--------|------|------|
| `initConnect` | 파이 → 스프링 | 접속 직후, USB 보드가 꽂히거나 뽑힐 때마다 |
| `command` | 스프링 → 파이 | 학생이 보드에 작업을 요청할 때 |
| `BoriException` | 파이 → 스프링 | `command`가 실패했을 때. 이유를 `code`와 `message`로 알린다 |
| `report` | 파이 → 스프링 | `command`가 성공해 보드가 결과를 냈을 때 |

**`command` 하나에는 답이 정확히 하나 온다.** 성공하면 `report`, 실패하면 `BoriException`이다. 둘 다 `command`의 `requestId`를 그대로 달고 온다.

정상 흐름:

```
파이                                  스프링
 │ ── WebSocket 접속 ───────────────▶ │
 │ ── initConnect ──────────────────▶ │  cloud_board 의 pi_id / usbSlot 갱신
 │                                    │
 │ ◀──────── command (requestId) ── │  학생이 보드·작업을 고름
 │  (검증 → 파일 받기 → 보드 실행)      │
 │ ── report (requestId) ───────────▶ │  성공: 결과 저장
 │ ── BoriException (requestId) ────▶ │  실패: 이유 저장 (둘 중 하나만 온다)
 │                                    │
 │ ── initConnect ──────────────────▶ │  USB 를 뽑거나 꽂으면 다시 보냄
```

---

## 2. 연결

### 2.1 접속 방향과 주소

- **파이가 클라이언트, 스프링이 서버다.** 스프링이 파이를 찾아가지 않는다.
- 접속 주소는 파이의 환경변수 `SPRING_WS_URL` 하나다. 경로는 스프링이 정하고 파이 `.env`에 적는다. (예: `ws://spring.example:8080/ws/pi`)
- 파이 한 대가 소켓 하나를 연다. `initConnect`, `command`, `report`, `BoriException`이 모두 그 소켓으로 다닌다. 보드가 스프링에 따로 접속하지 않는다.

### 2.2 핸드셰이크

| 항목 | 현재 구현 |
|------|-----------|
| 프로토콜 | 순수 WebSocket (RFC 6455). **STOMP·SockJS를 쓰지 않는다** |
| 서브프로토콜 | 없음 (`Sec-WebSocket-Protocol` 헤더를 보내지 않는다) |
| 인증 | 없음. 토큰·쿠키·`Authorization` 헤더를 보내지 않는다 |
| `Origin` 헤더 | 보내지 않는다 |
| 파이 식별 | 핸드셰이크에는 식별 정보가 없다. 첫 메시지 `initConnect.piSerial`로 식별한다 |
| TLS | `SPRING_WS_URL`이 `wss://`면 TLS로 접속한다 |

스프링은 접속을 받은 뒤 `initConnect`가 오기 전까지 그 세션이 어느 파이인지 알 수 없다. `initConnect`를 받고 나서 `piSerial → 세션`을 등록한다.

### 2.3 재접속

- 소켓이 끊기면 파이는 **3초 뒤** 다시 접속한다. 성공할 때까지 3초 간격으로 계속 시도한다.
- 다시 붙을 때마다 `initConnect`를 다시 보낸다.
- 같은 `piSerial`로 새 세션이 오면 스프링은 **이전 세션을 버리고 새 세션으로 교체**해야 한다.
- 세션이 끊기면 스프링은 그 파이의 보드를 모두 "연결 끊김"으로 처리한다. 다시 붙으면 `initConnect`가 최신 상태를 알려 준다.

### 2.4 연결 유지 (ping/pong)

파이는 Python `websockets` 라이브러리의 기본 설정을 쓴다.

| 항목 | 값 |
|------|----|
| 파이 → 스프링 ping 간격 | 20초 |
| pong 대기 시간 | 20초. 그 안에 pong이 없으면 파이가 소켓을 닫고 3초 뒤 재접속한다 |
| 스프링 → 파이 ping | 보내도 된다. 파이가 자동으로 pong을 보낸다 |
| 파이가 받는 메시지 크기 상한 | 1MiB |
| 접속(핸드셰이크) 대기 시간 | 10초 |

- 스프링(톰캣)은 ping에 자동으로 pong을 돌려주므로 따로 구현할 것은 없다.
- 모델을 보드에 쓰는 동안(최대 약 5분)에도 파이는 ping을 계속 보낸다. 그동안 답은 오지 않지만 소켓은 살아 있다.
- 프록시(nginx 등)를 사이에 둔다면 유휴 타임아웃이 ping 간격(20초)보다 길어야 한다.

---

## 3. 공통 규칙

- 모든 메시지는 **텍스트 프레임 하나에 JSON 객체 하나**다. 바이너리 프레임은 쓰지 않는다.
- 문자 인코딩은 UTF-8.
- 필드명은 **camelCase**다. 단, `report.payload.uart` 안쪽은 보드가 낸 JSON이라 snake_case다.
- 모든 메시지에 `type` 필드가 있다. 값은 `initConnect`, `command`, `report`, `BoriException` 넷 중 하나다. (`BoriException`만 대문자로 시작한다.)
- 파이는 명세에 없는 필드를 무시한다. 스프링도 모르는 필드를 무시하도록 구현해야 한다.
- **요청 ID로 짝을 맞춘다.** 스프링이 `command.requestId`에 넣은 문자열을 파이가 그 명령의 `report`나 `BoriException`의 `requestId`에 그대로 돌려준다. 파이는 이 값을 해석하지 않으므로 형식은 스프링이 정한다(UUID, 작업 번호 등). 스프링은 명령마다 다른 값을 써야 한다.
- 메시지에 시각이 없다. 스프링이 받은 시각을 기록한다. (`metric_sample.sampled_at`)

---

## 4. initConnect (파이 → 스프링)

파이에 지금 어떤 보드가 꽂혀 있는지 알린다. 스프링은 이 정보로 `cloud_board`의 `pi_id`와 `usbSlot`을 갱신한다.

### 4.1 형식

| 필드 | 타입 | 설명 |
|------|------|------|
| `type` | `"initConnect"` | |
| `piSerial` | string | 파이 시리얼. 스프링은 이 값으로 `host_pi`를 찾는다 |
| `ports` | array | 파이가 알고 있는 USB 칸. 없으면 `[]` |
| `ports[].usbSlot` | string | USB 칸 이름. 파이의 `/dev/serial/by-id` 아래 파일 이름 그대로다 |
| `ports[].serialCode` | string | 보드 시리얼. `cloud_board.serial_code`와 같다 |
| `ports[].online` | boolean | 지금 꽂혀 있으면 `true` |

```json
{
  "type": "initConnect",
  "piSerial": "10000000abcd1234",
  "ports": [
    { "usbSlot": "usb-FTDI_FT232R_A1B2-if00", "serialCode": "A1B2", "online": true },
    { "usbSlot": "usb-1a86_USB_Single_Serial_5A7B012345-if00", "serialCode": "5A7B012345", "online": false }
  ]
}
```

### 4.2 값이 만들어지는 방식 (현재 구현)

- `piSerial`: 파이의 장치 시리얼(`/sys/firmware/devicetree/base/serial-number`, 없으면 `/proc/cpuinfo`의 `Serial`). 개발 머신에서는 환경변수 `PI_SERIAL_CODE`로 대신 넣는다.
- `usbSlot`: `/dev/serial/by-id`의 항목 이름. 같은 보드를 같은 파이에 꽂으면 같은 이름이 나온다.
- `serialCode`: `usbSlot` 이름에서 `-if` 앞부분의 마지막 `_` 뒤 문자열이다.
  - `usb-FTDI_FT232R_A1B2-if00` → `A1B2`
  - 이름에 `_`가 없으면 빈 문자열 `""`이 된다. 스프링은 빈 `serialCode`를 등록되지 않은 보드로 다뤄야 한다.
- 파이는 한 번에 **최대 5칸**까지만 기억한다. 6번째로 꽂힌 보드는 목록에 나오지 않는다.

### 4.3 보내는 시점

- 소켓 접속 직후 1회.
- 그 뒤 1초마다(`USB_POLL_SECONDS`) USB 상태를 확인해서 **바뀐 것이 있을 때만** 다시 보낸다. 바뀐 것: 새 보드가 꽂힘, 보드가 뽑힘(`online: false`), 뽑혔던 보드가 다시 꽂힘, 같은 칸의 시리얼이 바뀜.

### 4.4 스프링이 해석하는 방법

- **매번 전체 목록이 온다.** 변경분만 오지 않는다. 받은 목록으로 그 파이의 상태를 통째로 덮어쓴다.
- 뽑힌 보드는 목록에서 사라지지 않고 `online: false`로 남는다. 단, 파이 프로세스가 재시작되면 그 전에 뽑힌 보드는 목록에서 빠진다. 따라서 **목록에 없는 칸도 연결 끊김으로 처리**한다.
- `online: false`인 칸으로 `command`를 보내면 `BoriException(PORT_CLOSED)`가 돌아온다.

---

## 5. command (스프링 → 파이)

스프링이 보드를 고른 뒤, 그 보드의 시리얼과 USB 칸을 함께 넘긴다. 파이는 보드를 다시 찾지 않고, 받은 칸에 그 시리얼이 꽂혀 있는지만 확인한다.

### 5.1 형식

| 필드 | 타입 | 필수 | 설명 |
|------|------|------|------|
| `type` | `"command"` | 예 | |
| `requestId` | string | 권장 | 스프링이 정하는 요청 ID. 파이가 답에 그대로 돌려준다. 없으면 답의 `requestId`가 `null`이다 |
| `serialCode` | string | 예 | 학생이 고른 보드 시리얼 |
| `usbSlot` | string | 예 | 그 보드가 꽂힌 칸. 직전 `initConnect`의 `ports[].usbSlot` 값 그대로 |
| `payload` | object | 예 | |
| `payload.artifactUrl` | string | 예 | 파이가 HTTP GET으로 받을 파일 주소 |
| `payload.sha256` | string | 예 | 파일의 SHA-256. **소문자 16진수 64자** |
| `payload.size` | integer | 예 | 파일 바이트 수 |
| `payload.exec` | object | 아니오 | 보드별 실행 형식. 생략하면 `{}` |

```json
{
  "type": "command",
  "requestId": "job-123",
  "serialCode": "A1B2",
  "usbSlot": "usb-FTDI_FT232R_A1B2-if00",
  "payload": {
    "artifactUrl": "https://spring.example/artifacts/job-123",
    "sha256": "0cfcdf19cdfdb49a603551d1582fb12685d8248068a9c7963e582eb5fc5a3532",
    "size": 1323164,
    "exec": { "kind": "esp32Model", "modelId": "anomaly_ae_int8" }
  }
}
```

필수 필드가 빠지거나 타입이 다르면 `BoriException(INVALID_COMMAND)`가 온다. `message`에 어느 필드가 틀렸는지 적혀 있다.

### 5.2 `artifactUrl` 조건

- **파이에서 닿는 주소여야 한다.** `localhost`, `127.0.0.1`, 스프링 내부망 전용 주소는 파이 입장에서 다른 곳을 가리킨다.
- 파이는 **헤더 없이 GET** 한다. 인증이 필요하면 주소 자체에 토큰을 넣는다(서명된 URL 등).
- 30초 안에 받지 못하면 `BoriException(DOWNLOAD_FAILED)`가 온다.
- 받은 파일의 길이가 `size`와 같고 SHA-256이 `sha256`과 같아야 한다. 다르면 `BoriException(HASH_MISMATCH)`가 온다. `sha256`은 대소문자까지 그대로 비교하므로 소문자로 보낸다.
- **파일이 필요 없는 명령도 `artifactUrl`은 받는다.** UART 명령(`esp32Uart`)이라도 파이는 URL을 내려받고 해시를 검증한다. 이때는 0바이트 파일을 가리키는 주소를 주고 아래 값을 쓴다.

  | 항목 | 값 |
  |------|----|
  | `size` | `0` |
  | `sha256` | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |

- `size` 상한은 100MB다(파이 환경변수 `ARTIFACT_MAX_BYTES`). 넘으면 파일을 받지 않고 `BoriException(OVERSIZE)`를 보낸다. ESP32 모델은 별도로 2MB(모델 칸 크기)를 넘으면 `BoriException(MODEL_OVERSIZE)`가 온다.

### 5.3 `exec` — 보드별 실행 형식

**파이는 `exec`를 해석하지 않고 보드 어댑터에 그대로 넘긴다.** 어떤 어댑터가 받을지는 `usbSlot` 이름으로 정해진다.

| 보드 | `usbSlot` 이름 조건 | 상태 |
|------|---------------------|------|
| ESP32 | `espressif` 또는 `esp32` 포함, 또는 CH9102(`1a86` + `Single_Serial`) | 구현됨 |
| 라즈베리파이 3 | `raspberry` 또는 `rpi3` 포함 | 미구현. `command`를 보내면 `BoriException(BOARD_NOT_SUPPORTED)`가 온다 |
| 그 외 | — | 헤더와 파일 바이트를 USB로 그대로 쓴다. 쓰기가 끝나도 바로 낼 결과가 없어서 이 경우만 답이 따로 오지 않는다 |

#### ESP32: UART 명령

보드에 한 글자 명령을 보내고, 보드가 낸 JSON 한 줄을 `report`로 올린다.

```json
{ "kind": "esp32Uart", "command": "m" }
```

| `command` | 의미 | 보드 응답 `uart.type` | 파이의 응답 대기 시간 |
|-----------|------|------------------------|------------------------|
| `m` | 보드 정보 (펌웨어, 올라간 모델 ID·체크섬, 메모리) | `info` | 2초 |
| `i` | 추론 1회 (패키지에 든 데모 입력) | `inference` | 2초 |
| `b` | 속도 측정 (반복 실행) | `bench` | 5초 |
| `a` | 정확도 평가 (패키지에 든 평가 샘플 전체) | `eval` | 45초 |
| `l` | 올라간 모델의 라벨 목록 | `labels` | 2초 |
| `p` | 보드가 5초마다 스스로 재는 주기 측정을 켜거나 끔(누를 때마다 반대로) | `periodic` | 2초 |

- `command`는 앞뒤 공백을 떼고 소문자로 바꿔서 본다.
- 보드가 명령을 할 수 없다고 답하면(모델이 없음, 평가 샘플이 없음, 추론 실패) 대기 시간을 다 채우지 않고 바로 `BoriException`이 온다.
- `kind`가 `esp32Demo`여도 `esp32Uart`와 똑같이 동작한다(이전 이름).

#### ESP32: 모델 올리기

`artifactUrl`의 파일(BTF1 모델 패키지)을 보드의 모델 칸에 쓰고, 다시 부팅한 보드의 정보(`m` 응답)를 `report`로 올린다.

```json
{ "kind": "esp32Model", "modelId": "sine_regression" }
```

- **`kind`가 `esp32Uart`/`esp32Demo`가 아니면 모두 모델 올리기로 처리한다.** `exec`가 `{}`이거나, `esp32Uart`인데 `command`가 위 표에 없는 글자여도 모델 올리기가 된다. 이때 파일이 BTF1 패키지가 아니면 `BoriException(INVALID_PACKAGE)`가 온다.
- `modelId`는 파이가 읽지 않는다. 실제 모델 ID는 패키지 헤더에 들어 있다. 기록용으로만 넣는다.
- 보드에 이미 같은 체크섬의 모델이 올라가 있으면 쓰지 않고 바로 현재 정보를 올린다(약 1초).
- 보드의 모델 칸은 **하나**다. 새 모델을 올리면 이전 모델은 지워진다.
- 파일은 BTF1 패키지여야 한다. `.tflite` 파일 그대로나 MLP1 패키지는 거절된다.

---

## 6. BoriException (파이 → 스프링)

**`command`가 실패하면 보낸다.** 접수 단계에서 거절한 경우뿐 아니라, 파일을 받다가 또는 보드에 넣다가 실패한 경우도 모두 이 메시지로 온다. 실패한 `command`에는 `report`가 오지 않는다.

### 6.1 형식

| 필드 | 타입 | 설명 |
|------|------|------|
| `type` | `"BoriException"` | |
| `piSerial` | string | 파이 시리얼 |
| `usbSlot` | string \| null | 실패한 `command`의 `usbSlot`. 메시지를 읽지 못했으면 `null` |
| `requestId` | string \| null | 실패한 `command`의 `requestId`. 없었거나 읽지 못했으면 `null` |
| `code` | string | 실패한 이유. 아래 표 |
| `message` | string \| null | 사람이 읽을 한국어 설명. 화면에 그대로 보여 줘도 된다 |

```json
{
  "type": "BoriException",
  "piSerial": "10000000abcd1234",
  "usbSlot": "usb-1a86_USB_Single_Serial_5A7B012345-if00",
  "requestId": "job-123",
  "code": "MODEL_LOAD_FAILED",
  "message": "보드 런타임에 없는 연산(op)을 씁니다. 지원 op만 쓰도록 모델을 바꿔야 합니다. (보드 코드 unsupported_op)"
}
```

### 6.2 코드

파이가 일하는 순서대로 적었다. 처음 걸린 이유 하나만 온다.

| code | 언제 | 보드의 모델 상태 |
|------|------|------------------|
| `UNKNOWN_PORT` | 파이가 모르는 `usbSlot`이거나, 그 칸의 시리얼이 `serialCode`와 다름 | 그대로 |
| `PORT_CLOSED` | 칸은 알지만 보드가 뽑혀 있음(`online: false`), 또는 장치 파일이 없음 | 그대로 |
| `OVERSIZE` | `payload.size`가 0보다 작거나 파일 상한(100MB)을 넘음. 파일을 받지 않는다 | 그대로 |
| `INVALID_COMMAND` | 메시지가 JSON 객체가 아니거나, `command`의 필수 필드가 없거나 타입이 다름 | 그대로 |
| `DOWNLOAD_FAILED` | `artifactUrl`에서 파일을 받지 못함(닿지 않는 주소, 404, 30초 초과) | 그대로 |
| `HASH_MISMATCH` | 받은 파일의 크기나 SHA-256이 `payload.size`/`payload.sha256`과 다름 | 그대로 |
| `BOARD_NOT_SUPPORTED` | 어댑터가 아직 없는 보드(라즈베리파이 3) | 그대로 |
| `INVALID_PACKAGE` | 파일이 BTF1 패키지가 아니거나 헤더·크기·crc32가 맞지 않음(LFS 포인터, HTML, `.tflite` 그대로 포함) | 그대로 |
| `UNSUPPORTED_FORMAT` | MLP1 패키지. 이 보드 펌웨어(`tflm_runtime`)가 읽지 못함 | 그대로 |
| `MODEL_OVERSIZE` | 패키지가 보드의 모델 칸(2MB)보다 큼 | 그대로 |
| `BOARD_SILENT` | 쓰기 전 보드 확인(`m`)에 응답이 없음 | 그대로 |
| `FIRMWARE_MISMATCH` | 보드 펌웨어가 `tflm_runtime`이 아님 | 그대로 |
| `ESPTOOL_MISSING` | 파이에 esptool이 없거나 실행하지 못함 | 그대로 |
| `FLASH_FAILED` | esptool이 실패함. `message`에 esptool 출력 마지막 3줄이 붙는다 | **알 수 없음** |
| `FLASH_TIMEOUT` | esptool이 240초 안에 끝나지 않음 | **알 수 없음** |
| `BOOT_CHECK_FAILED` | 쓴 뒤 20초 안에 보드가 같은 체크섬을 보고하지 않음 | **알 수 없음** |
| `MODEL_LOAD_FAILED` | 쓰기는 됐지만 보드가 모델을 불러오지 못함. `message` 끝에 보드 코드가 붙는다 | 새 패키지가 쓰였으나 실행 불가 |
| `UART_FAILED` | UART 명령에 제때 응답이 없거나 포트를 열지 못함 | 그대로 |
| `MODEL_NOT_LOADED` | 보드에 불러온 모델이 없는데 `i`/`b`/`a`/`l`을 보냄. 보드가 바로 거절한다 | 그대로 |
| `NO_EVAL_SAMPLES` | 평가 샘플이 없는 패키지에 `a`를 보냄. 보드가 바로 거절한다 | 그대로 |
| `INVOKE_FAILED` | 보드가 추론 실행에 실패함 | 그대로 |
| `DEPLOY_FAILED` | 위에 해당하지 않는, 보드에 넣는 중의 오류 | **알 수 없음** |

- `UNKNOWN_PORT`를 받으면 `cloud_board`의 칸 정보가 낡은 것이다. 최신 `initConnect` 기준으로 다시 고른다.
- `MODEL_LOAD_FAILED`의 보드 코드: `no_package`, `package_invalid`, `checksum_mismatch`, `unsupported_op`, `arena_alloc_failed`, `arena_too_small`, `model_crashed`.
- 보드의 모델 상태가 "알 수 없음"인 코드를 받으면, 스프링은 그 보드의 현재 모델을 확정하지 말고 `m` 명령으로 다시 확인해야 한다.
- **모르는 `code`가 와도 실패로 처리할 수 있게 구현한다.** 보드 기종이 늘면 코드도 늘어난다. 분기는 `code`로 하고, `message`의 문구에 기대지 않는다.

### 6.3 `requestId`가 `null`인 BoriException

파이가 메시지에서 `requestId`를 읽지 못한 경우다. 스프링이 보낸 텍스트가 JSON 객체가 아니거나, `requestId`가 문자열이 아니거나, `command`에 `requestId`를 넣지 않았을 때 온다. 이때는 어느 명령의 실패인지 파이가 알려 줄 수 없으므로, 스프링은 그 파이에서 진행 중이던 명령의 실패로 처리한다.

---

## 7. report (파이 → 스프링)

`command`가 성공해 보드가 낸 결과를 올린다. 실패는 `report`로 오지 않고 `BoriException`으로 온다.

### 7.1 형식

| 필드 | 타입 | 설명 |
|------|------|------|
| `type` | `"report"` | |
| `requestId` | string \| null | 이 결과를 낸 `command`의 `requestId`. 명령 없이 보드가 스스로 낸 값이면 `null` |
| `piSerial` | string | 파이 시리얼 |
| `usbSlot` | string | 결과를 낸 보드의 칸 |
| `serialCode` | string | 그 보드의 시리얼 |
| `payload.cpuPct` | number \| null | CPU(%) |
| `payload.memPct` | number \| null | 메모리 사용률(%) |
| `payload.fps` | number \| null | 초당 추론 횟수 |
| `payload.tempC` | number \| null | 온도(℃) |
| `payload.powerW` | number \| null | 전력(W) |
| `payload.errorRate` | number \| null | 오류율(%) |
| `payload.uart` | object | 보드가 UART로 낸 JSON (ESP32) |

- 지표 6개는 **항상 들어 있다.** 값이 없으면 `null`이고 `0`으로 채우지 않는다. 스프링은 `null`을 "측정하지 않음"으로 저장해야 한다.
- 스프링은 받은 시각을 `metric_sample.sampled_at`에 적는다.

### 7.2 ESP32에서 지표가 채워지는 방식 (현재 구현)

ESP32 보드는 지표 6개를 직접 내지 않는다. 파이가 보드 응답(`uart`)에서 아래처럼 뽑아 채운다. 표에 없는 칸은 `null`이다.

| `uart.type` | 채워지는 지표 | 계산 |
|-------------|---------------|------|
| `info` (`m`, 모델 올리기 성공) | `memPct` | `(1 - heap_free / heap_total) × 100`, 소수 둘째 자리 |
| `inference` (`i`) | `fps` | `1,000,000 / latency_us` |
| `bench` (`b`) | `fps` | 보드가 낸 `fps` 그대로 |
| `eval` (`a`) | `fps`, `errorRate` | `fps = 1,000,000 / avg_us`, `errorRate = (1 - accuracy) × 100` |

`cpuPct`, `tempC`, `powerW`는 ESP32에서 항상 `null`이다. 정확한 원본 값이 필요하면 `payload.uart`를 읽는다.

### 7.3 `payload.uart` — 보드 응답

보드가 낸 JSON 한 줄이다. 파이가 아는 필드만 남기고(아래 표), 값은 바꾸지 않는다. 필드명은 보드 펌웨어를 따라 snake_case다.

| `uart.type` | 필드 |
|-------------|------|
| `info` | `proto`, `firmware_id`, `board{chip, cores, revision, cpu_freq_mhz, flash_bytes, psram_bytes, wifi, bt, ai_accelerator, fw_version, idf_version}`, `baud`, `registered_ops`, `supported_models[]`, `model{runtime, loaded, id, task, input, output, arena_alloc_bytes, arena_used_bytes, max_arena_bytes, eval_samples, ops, size_bytes, checksum, label_count, labels[], load_error}`, `memory` |
| `inference` | `input`, `task`, `pred`, `label`, `score`, `expected`, `correct`, `latency_us`, `output[]`, `output_count`, `abs_err`, `memory` |
| `bench` | `iterations`, `total_us`, `avg_us`, `min_us`, `max_us`, `fps`, `budget_ms`, `heap_before`, `heap_after`, `memory` |
| `labels` | `count`, `labels[]`, `shown`, `truncated` (한 줄 1KB 제한으로 다 싣지 못하면 `truncated: true`) |
| `periodic` | `enabled`, `interval_ms` |
| `eval` | `source`, `model`, `task`, `samples`, `labeled`, `correct`, `accuracy`, `invoke_errors`, `error_rate`, `total_us`, `avg_us`, `min_us`, `max_us`, `wall_ms`, `mean_abs_err`, `memory` |

- `memory`는 `{heap_free, heap_min_free, heap_total, internal_free, stack_free}`(바이트)다.
- 보드가 내지 않은 필드는 빠진다. 모델 종류(분류/회귀/점수)에 따라 나오는 필드가 다르다. **모든 필드를 선택 항목으로 다뤄야 한다.**
- `info.model`과 `info.board`는 보드가 낸 객체가 통째로 온다. 지금 어떤 모델이 올라가 있는지는 `uart.model.id`와 `uart.model.checksum`(예: `"0xfc8a647d"`)으로 판단한다. 사용자 모델은 기본 모델과 `id`가 같을 수 있으니 **체크섬을 먼저** 비교한다.

`m` 명령의 결과 예:

```json
{
  "type": "report",
  "requestId": "job-124",
  "piSerial": "10000000abcd1234",
  "usbSlot": "usb-1a86_USB_Single_Serial_5A7B012345-if00",
  "serialCode": "5A7B012345",
  "payload": {
    "cpuPct": null,
    "memPct": 58.0,
    "fps": null,
    "tempC": null,
    "powerW": null,
    "errorRate": null,
    "uart": {
      "type": "info",
      "proto": 2,
      "firmware_id": "tflm_runtime",
      "board": { "chip": "ESP32", "cores": 2, "cpu_freq_mhz": 240 },
      "baud": 115200,
      "registered_ops": 71,
      "supported_models": ["sine_regression"],
      "model": { "runtime": "tflm", "loaded": true, "id": "sine_regression", "checksum": "0xfc8a647d" },
      "memory": { "heap_free": 132616, "heap_min_free": 132616, "heap_total": 315776, "internal_free": 209804, "stack_free": 7952 }
    }
  }
}
```

`a` 명령의 결과 예 (`payload` 부분):

```json
{
  "cpuPct": null, "memPct": null, "tempC": null, "powerW": null,
  "fps": 555.56,
  "errorRate": 1.33,
  "uart": {
    "type": "eval", "source": "package", "model": "cnn_mnist_int8", "task": "classification",
    "samples": 150, "labeled": 150, "correct": 148, "accuracy": 0.9867,
    "invoke_errors": 0, "error_rate": 0.0,
    "total_us": 270000, "avg_us": 1800.0, "min_us": 1790, "max_us": 1850, "wall_ms": 300
  }
}
```

### 7.4 성공의 의미

`report`가 왔다는 것 자체가 그 `command`의 성공이다.

| `command` 종류 | 성공 `report`의 `uart.type` | 실패 |
|----------------|------------------------------|------|
| UART 명령 `m` / `i` / `b` / `a` / `l` / `p` | `info` / `inference` / `bench` / `eval` / `labels` / `periodic` | `BoriException` |
| 모델 올리기 | `info` (`uart.model.loaded == true`) | `BoriException` |

모델 올리기가 성공하면 `uart.model.checksum`이 올린 패키지의 crc32와 같다. 파이가 이 값을 확인한 뒤에만 성공 `report`를 보낸다.

### 7.5 이전 방식과의 차이

이전 L2는 접수 이후의 오류를 `report`의 `payload.uart`에 `{"type":"error","source":"l2","code":"flash_failed",...}` 형태로 담아 올렸다. **지금은 그렇게 올리지 않는다.** 같은 오류가 대문자 코드의 `BoriException`으로 온다(`flash_failed` → `FLASH_FAILED`, 모델 칸 초과 `oversize` → `MODEL_OVERSIZE`).

---

## 8. 처리 순서와 시간

### 8.1 명령은 파이 한 대당 한 번에 하나씩 처리된다

파이는 소켓에서 메시지를 하나 꺼내 **그 처리가 끝난 뒤에** 다음 메시지를 꺼낸다.

- 한 파이에 `command`를 연달아 보내면 보낸 순서대로 하나씩 처리된다. 결과도 그 순서로 온다.
- **보드가 달라도 같은 파이면 기다린다.** 한 보드에 모델을 쓰는 동안(최대 약 5분) 같은 파이의 다른 보드로 보낸 `command`는 시작되지 않는다.
- `command` 하나에는 답이 **정확히 하나** 온다. 성공이면 `report`, 실패면 `BoriException`이고 둘 다 오는 경우는 없다. (기종이 등록되지 않은 칸만 예외다. [5.3](#53-exec--보드별-실행-형식))
- 답은 `requestId`로 짝을 맞추므로 여러 명령을 미리 보내 두어도 섞이지 않는다. 다만 뒤 명령은 앞 명령이 끝날 때까지 시작되지 않으니, 스프링의 대기 시간은 앞에 쌓인 명령의 시간까지 더해서 잡아야 한다. 파이마다 진행 중인 명령을 하나로 두는 편이 단순하다.
- 같은 보드에 두 학생이 동시에 모델을 올리지 못하게 막는 것(예약/세션)은 스프링의 책임이다.

### 8.2 걸리는 시간

`command`를 보낸 뒤 답(`report` 또는 `BoriException`)이 오기까지의 최대 시간이다. 앞에 처리 중인 명령이 없을 때 기준이다.

| 작업 | 보통 | 최대 | 최대 시간의 구성 |
|------|------|------|------------------|
| 접수 단계의 거절 (`UNKNOWN_PORT`, `PORT_CLOSED`, `OVERSIZE`, `INVALID_COMMAND`) | 즉시 | 1초 미만 | 파일을 받기 전에 판단 |
| `m`, `i` | 1초 안 | 32초 | 파일 받기 30초 + 응답 대기 2초 |
| `b` | 2~3초 | 35초 | 30초 + 5초 |
| `a` | 모델에 따라 수 초~33초 | 75초 | 30초 + 45초 |
| 모델 올리기 (이미 같은 모델) | 약 1초 | 32초 | 30초 + 보드 확인 2초 |
| 모델 올리기 (새로 쓰기) | 약 20초 | 약 300초 | 30초 + 확인 2초 + 쓰기 240초 + 부팅 대기 3초 + 부팅 확인 20초 |

스프링의 대기 시간은 이 최대값보다 조금 길게 잡는다(권장: UART 명령 40초, `a` 80초, 모델 올리기 310초). 이 시간이 지나도록 아무것도 오지 않으면 [9장](#9-command의-답이-오지-않는-경우)의 경우다.

### 8.3 재접속과 결과

- 명령을 처리하는 중에 소켓이 끊기면, 파이는 그 답을 들고 있다가 **다시 붙은 뒤 `initConnect` 다음에 보낸다.** 답에는 `requestId`가 그대로 있다. 최근 20개까지 보관한다.
- 보드 쪽 작업 자체는 끝까지 진행된다. 모델 쓰기 도중에 소켓이 끊겨도 쓰기는 멈추지 않는다.
- 따라서 스프링은 소켓이 끊겨도 진행 중이던 명령을 바로 실패로 끝내지 말고, 대기 시간이 남아 있으면 재접속 뒤에 오는 답을 기다린다.
- 파이 프로세스가 재시작되면 보관하던 답은 사라진다. 이때는 대기 시간이 지난 뒤 `m` 명령으로 보드 상태를 확인한다.
- 스프링이 이미 끝낸(시간 초과 처리한) `requestId`의 답이 늦게 오면, 명령 결과로는 쓰지 않더라도 `report`는 그 보드의 최신 상태로 저장해도 된다.

---

## 9. command의 답이 오지 않는 경우

파이는 `command`가 실패하면 반드시 `BoriException`으로 이유를 알린다. 파일을 받지 못했거나, 해시가 다르거나, 형식이 틀린 경우도 마찬가지다. **조용히 버리는 `command`는 없다.**

그래도 답이 오지 않을 수 있는 경우는 아래뿐이다. 스프링은 [8.2](#82-걸리는-시간)의 대기 시간으로 감지한다.

| 경우 | 설명 | 스프링이 할 일 |
|------|------|----------------|
| 처리 중에 소켓이 끊김 | 답이 사라지지는 않는다. 다시 붙은 뒤에 온다 | 대기 시간 안에서 재접속 뒤의 답을 기다린다 |
| 파이 프로세스가 죽거나 재시작됨 | 보관하던 답도 함께 사라진다 | 진행 중이던 명령을 "결과 모름"으로 끝내고, 다시 붙으면 `m`으로 확인 |
| 앞 명령이 아직 처리 중 | 답이 없는 것이 아니라 순서를 기다리는 중이다 | 대기 시간에 앞 명령의 시간을 더한다 |
| `type`이 `command`가 아닌 메시지 | 파이는 모르는 `type`을 무시한다. 답하지 않는다 | `type`을 확인한다 |
| 기종이 등록되지 않은 칸 | 파일을 USB로 쓰기만 하고 바로 낼 결과가 없다 | 그 보드가 스스로 내는 `report`(`requestId: null`)를 기다린다 |

실패가 나도 소켓은 끊기지 않고, 다음 `command`는 정상 처리된다.

---

## 10. Spring Boot 구현 안내

L2가 요구하는 조건을 스프링 쪽 설정으로 옮긴 것이다. 코드는 형태를 보여 주는 예시다.

### 10.1 엔드포인트

STOMP(`@EnableWebSocketMessageBroker`)가 아니라 **순수 WebSocket 핸들러**(`@EnableWebSocket` + `TextWebSocketHandler`)로 받는다. 파이는 STOMP 프레임을 보내지 않는다.

```java
@Configuration
@EnableWebSocket
public class PiWebSocketConfig implements WebSocketConfigurer {

    private final PiSocketHandler piSocketHandler;

    public PiWebSocketConfig(PiSocketHandler piSocketHandler) {
        this.piSocketHandler = piSocketHandler;
    }

    @Override
    public void registerWebSocketHandlers(WebSocketHandlerRegistry registry) {
        // 파이의 SPRING_WS_URL 이 이 경로를 가리킨다. SockJS 를 붙이지 않는다.
        registry.addHandler(piSocketHandler, "/ws/pi");
    }

    @Bean
    public ServletServerContainerFactoryBean webSocketContainer() {
        ServletServerContainerFactoryBean container = new ServletServerContainerFactoryBean();
        // 톰캣 기본 텍스트 버퍼는 8KB 다. report 가 이보다 크면 세션이 닫히므로 넉넉히 잡는다.
        container.setMaxTextMessageBufferSize(1024 * 1024);
        return container;
    }
}
```

- 파이는 `Origin` 헤더와 인증 정보를 보내지 않는다. 이 경로는 Spring Security에서 로그인 없이 열려 있어야 하고, CSRF 검사 대상에서도 빠져야 한다.
- 인증이 없으므로 이 경로는 교내망 등 신뢰하는 구간에서만 열어 두는 것을 권한다. ([11.2](#112-아직-정하지-못한-것) 3번)

### 10.2 세션 관리

- `afterConnectionEstablished`: 아직 어느 파이인지 모른다. 세션만 보관한다.
- `initConnect` 수신: `piSerial → 세션`을 등록한다. 같은 `piSerial`의 이전 세션이 있으면 닫고 교체한다. `ports`로 `cloud_board`를 갱신한다.
- `afterConnectionClosed`: 그 세션이 현재 등록된 세션일 때만 그 파이의 보드를 연결 끊김으로 바꾼다. (교체된 옛 세션이 늦게 닫히면서 새 세션의 상태를 지우지 않게 한다.)
- `WebSocketSession.sendMessage`는 동시에 호출하면 안 된다. 여러 스레드에서 `command`를 보낼 수 있다면 `ConcurrentWebSocketSessionDecorator`로 감싸거나 파이별로 직렬화한다.

### 10.3 메시지 파싱

- `type` 값으로 분기한다: `initConnect`, `report`, `BoriException`.
- `report`와 `BoriException`은 `requestId`로 진행 중인 명령을 찾아 끝낸다. `requestId`가 `null`인 `report`는 명령과 무관한 측정값으로 저장한다.
- `BoriException.code`는 enum으로 묶더라도 **모르는 값을 받아도 예외가 나지 않게** 한다(문자열로 받고 모르는 값은 "기타 실패"로).
- DTO에는 `@JsonIgnoreProperties(ignoreUnknown = true)`를 붙인다.
- `report.payload`의 지표 6개는 `Double`(null 허용)로 받는다. `double`로 받으면 `null`이 `0`이 된다.
- `report.payload.uart`는 보드·모델마다 필드가 달라지므로 `JsonNode`(또는 `Map<String, Object>`)로 받아 원본을 저장하고, 필요한 값만 꺼내 쓴다.

```java
@Override
protected void handleTextMessage(WebSocketSession session, TextMessage message) throws Exception {
    JsonNode body = objectMapper.readTree(message.getPayload());
    switch (body.path("type").asText()) {
        case "initConnect"   -> onInitConnect(session, objectMapper.treeToValue(body, InitConnect.class));
        case "report"        -> onReport(objectMapper.treeToValue(body, Report.class));
        case "BoriException" -> onBoriException(objectMapper.treeToValue(body, BoriExceptionMessage.class));
        default              -> log.warn("모르는 메시지: {}", body.path("type").asText());
    }
}
```

### 10.4 `command` 보내기 전 확인

1. 그 보드의 파이 세션이 열려 있는가. 없으면 보내지 않고 학생에게 연결 끊김을 알린다.
2. 최신 `initConnect`에서 그 칸이 `online: true`인가.
3. 그 파이에 진행 중인 명령이 없는가. 있으면 대기 시간을 더한다. ([8.1](#81-명령은-파이-한-대당-한-번에-하나씩-처리된다))
4. `artifactUrl`이 파이에서 열리는 주소인가. `sha256`은 소문자 16진수인가. `size`는 실제 바이트 수와 같은가.
5. 새 `requestId`를 만들어 `command`에 넣고, `requestId → 진행 중인 명령`으로 기억한다.
6. 보낸 뒤 [8.2](#82-걸리는-시간)의 대기 시간을 건다. 같은 `requestId`의 `report`(성공), `BoriException`(실패), 시간 초과 중 하나로 끝낸다.

### 10.5 아티팩트 서빙

- 파이가 헤더 없이 GET 할 수 있는 HTTP 엔드포인트가 필요하다. (예: `GET /artifacts/{id}?token=...`)
- UART 명령용으로 **0바이트 응답을 주는 주소** 하나를 둔다.
- 응답은 파일 바이트 그대로여야 한다. 압축 전송(gzip)이나 HTML 오류 페이지가 섞이면 해시가 달라져 `HASH_MISMATCH`가 온다.

---

## 11. 합의가 필요한 항목

### 11.1 L2에서 정해 구현한 것 (L1 확인 필요)

아래는 L2 쪽에서 방향을 정해 이미 구현했다. 스프링이 이 형식을 받는다는 전제로 이 문서를 썼다. L1에서 다른 의견이 있으면 조정한다.

1. **실패는 모두 `BoriException`으로, 코드를 이유별로 나눈다.** 코드를 3개에서 22개로 늘렸고 `message`를 추가했다. 이전에 `report`의 `payload.uart.type: "error"`로 올리던 L2 오류는 없앴다. ([6장](#6-boriexception-파이--스프링))
2. **요청 ID.** `command.requestId`를 받아 `report.requestId`와 `BoriException.requestId`로 돌려준다. ([3장](#3-공통-규칙))
3. **조용한 실패를 없앴다.** 파일 받기 실패(`DOWNLOAD_FAILED`), 해시·크기 불일치(`HASH_MISMATCH`), 형식 오류(`INVALID_COMMAND`), 미지원 보드(`BOARD_NOT_SUPPORTED`)를 모두 `BoriException`으로 알린다. ([9장](#9-command의-답이-오지-않는-경우))
4. **끊긴 동안의 답을 보관한다.** 처리 중 소켓이 끊기면 답을 들고 있다가 다시 붙은 뒤 보낸다. ([8.3](#83-재접속과-결과))

### 11.2 아직 정하지 못한 것

1. **`exec` 이름.** L2는 `esp32Uart` / `esp32Model`을 쓴다. 스프링이 이 이름을 그대로 쓸지.
2. **지표의 의미.** `docs/api.md`는 "파이는 payload를 바꾸지 않는다", "`errorRate`는 실패 비율이고 정확도가 아니다"라고 적는다. 그런데 ESP32는 지표를 직접 내지 않아서, 현재 구현은 파이가 보드 응답에서 계산해 채우고 `errorRate`에는 `(1 - 정확도) × 100`을 넣는다([7.2](#72-esp32에서-지표가-채워지는-방식-현재-구현)). 이 계산을 계약으로 인정할지, 지표를 `null`로 두고 스프링이 `uart`에서 직접 읽을지.
3. **인증.** 지금은 누구든 `piSerial`만 대면 파이로 접속할 수 있다. 접속 토큰(쿼리 문자열이나 헤더)을 둘지.
4. **모델 호스팅.** L2는 `artifactUrl`만 받는다. 사용자 모델 업로드, GitHub 링크 해석, BTF1 검증, 파일 서빙은 스프링 쪽 책임으로 가정하고 있다(지금은 `mock/layer1`에 구현돼 있다).
5. **동시 사용.** 보드의 모델 칸이 하나라서 두 학생이 같은 보드를 동시에 쓰면 서로의 모델을 덮어쓴다. 스프링의 예약/세션으로 막을지, L2에 보드별 잠금을 둘지.
6. **프록시 타임아웃.** 모델 쓰기 동안 최대 약 5분간 답이 없다. ping은 20초마다 오가지만, 중간 프록시가 ping을 유휴 해제로 치지 않는 설정이면 끊길 수 있다.
