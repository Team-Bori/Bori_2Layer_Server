# Bori 2Layer API

> **폐기된 규격입니다 (2026-11-30).** 실제 스프링(L1)은 이 문서의 `command`/`report` 규약을 쓰지 않습니다.
> 기준은 L1 저장소의 [`docs/protocol/l1-l2-websocket.md`](https://github.com/Team-Bori/Bori_1Layer_Server/blob/develop/docs/protocol/l1-l2-websocket.md)이고, L2 구현은 `app/api/ws/relay_session.py`입니다.
> 이 문서는 `mock/layer1`(가짜 L1, `SPRING_PROTOCOL=legacy`)이 쓰는 예전 규격의 기록으로만 남겨 둡니다.

파이 5에서 도는 중계 서버 명세. 이 파일이 스프링·보드 Agent와의 계약이다.

| 항목 | 값 |
|------|----|
| 스프링 소켓 | 환경 변수 `SPRING_WS_URL` (파이 → 스프링, 나가는 연결) |
| Swagger | `http://<파이>:8000/docs` |
| 메시지 형식 | JSON. 필드명은 camelCase |
| 공통 필드 | `type` |

상태 표시: `구현됨` / `예정`. 예정 항목은 필드만 잡아 둔 것이다.

## 한 번 실행할 때

1. 스프링은 학생이 고른 보드(예: Jetson Nano)의 `serialCode`로 `cloud_board`를 찾는다. 그 행의 `pi_id`와 `usbSlot`이, 그 보드가 꽂힌 파이와 USB 칸이다. 이 값은 직전 `initConnect`로 적혀 있다.
2. 스프링은 그 파이와 이미 연결된 WebSocket으로 `command`를 보낸다. 내용에 보드 `serialCode`와 `usbSlot`이 들어 있다.
3. 파이는 그 칸에 지금 그 시리얼이 꽂혀 있는지 확인한 뒤, 파일을 그 USB로 넣는다.
4. 보드 Agent가 건네받은 코드 또는 AI 모델을 실행하고, 성능 추이를 USB로 파이에게 보낸다.
5. 파이는 그 추이를 `report`로 만들어, 스프링과 이미 연결된 그 WebSocket으로 보낸다. 보드가 스프링에 소켓을 따로 열지 않는다.
6. 어느 단계에서든 실패하면 파이는 `report` 대신 `BoriException`으로 이유를 알린다. `command` 하나에는 `report`나 `BoriException` 중 하나가 답으로 온다.

---

## WebSocket

상태: 연결, `initConnect`, `command`, `report`, `BoriException`이 구현됨.

- 파이가 `SPRING_WS_URL`로 접속한다.
- 붙는 즉시 `initConnect`를 보낸다.
- 끊기면 다시 붙고, 붙을 때마다 `initConnect`를 다시 보낸다.
- 파이 번호(`host_pi.id`)는 이 메시지로 받지 않는다. 스프링이 `piSerial`로 찾는다.

### initConnect

상태: 구현됨

방향: 파이 → 스프링

보내는 시점: 소켓 연결 직후. USB가 바뀌면 다시 보낸다.

| 필드 | 타입 | 설명 |
|------|------|------|
| `type` | `"initConnect"` | |
| `piSerial` | string | 파이 시리얼 |
| `ports` | array | 지금 꽂힌 USB 보드. 없으면 `[]` |
| `ports[].usbSlot` | string | `/dev/serial/by-id` 이름 |
| `ports[].serialCode` | string | 보드 시리얼. `cloud_board.serial_code`와 같다 |
| `ports[].online` | boolean | 지금 꽂혀 있으면 true |

```json
{
  "type": "initConnect",
  "piSerial": "10000000abcd1234",
  "ports": [
    {
      "usbSlot": "usb-FTDI_FT232R_A1B2-if00",
      "serialCode": "A1B2",
      "online": true
    }
  ]
}
```

### command

상태: 구현됨

방향: 스프링 → 파이 → 해당 USB 보드

스프링이 보드를 고른 뒤, 그 보드의 시리얼과 USB 칸을 함께 넘긴다. 파이는 둘을 다시 찾지 않는다.

| 필드 | 타입 | 설명 |
|------|------|------|
| `type` | `"command"` | |
| `requestId` | string | 스프링이 정하는 요청 ID. 파이는 해석하지 않고, 이 명령의 `report`나 `BoriException`에 그대로 돌려준다. 생략하면 답의 `requestId`가 `null`이다 |
| `serialCode` | string | 학생이 고른 보드 시리얼 |
| `usbSlot` | string | 그 보드가 꽂힌 USB 칸. 스프링이 `initConnect`로 알아 둔 값 |
| `payload.artifactUrl` | string | 압축 파일을 받을 주소. 보드에는 넘기지 않는다 |
| `payload.sha256` | string | 파일 해시 |
| `payload.size` | number | 파일 바이트 수 |
| `payload.exec` | object | 보드에 전달할 코드 또는 AI 모델 실행 형식. 필드는 아래에서 채운다 |

```json
{
  "type": "command",
  "requestId": "job-123",
  "serialCode": "A1B2",
  "usbSlot": "usb-FTDI_FT232R_A1B2-if00",
  "payload": {
    "artifactUrl": "https://spring.example/artifacts/job-123",
    "sha256": "",
    "size": 0,
    "exec": {}
  }
}
```

`exec` 필드:

파이는 `exec`의 내용을 해석하지 않고 보드 어댑터에 넘긴다. ESP32 어댑터(`Esp32Board`)는 두 가지를 알아본다.

| `exec` | 동작 | artifact |
|--------|------|----------|
| `{"kind":"esp32Uart","command":"m"}` | UART 명령 한 글자(`m` 정보, `i` 추론, `b` 속도, `a` 정확도, `l` 라벨 목록, `p` 주기 측정 켜기/끄기)를 보내고 응답 JSON 한 줄을 report로 올린다 | 0바이트도 된다 |
| `{"kind":"esp32Model","modelId":"..."}` (그 외 `kind`) | artifact(BTF1 패키지)를 모델 칸 `0x200000`에 esptool로 쓰고, 부팅 후 체크섬을 확인한 뒤 `m` 응답을 report로 올린다. 체크섬이 같으면 쓰지 않는다 | BTF1 패키지 |

UART 명령이나 모델 올리기가 실패하면 `report`가 아니라 `BoriException`으로 알린다. 코드는 아래 BoriException 표에 있다.

보드가 USB로 받는 값: `size`, `sha256`, `exec`, 압축 파일 바이트.

### report

상태: 구현됨

방향: 보드 → 파이 → 스프링

`command`가 성공해 보드가 결과를 냈을 때 보낸다. 파이는 `payload`를 바꾸지 않는다. 측정할 수 없는 값은 `null`이다. `0`으로 채우지 않는다.

| 필드 | 타입 | 설명 |
|------|------|------|
| `type` | `"report"` | |
| `requestId` | string \| null | 이 결과를 낸 `command`의 `requestId`. 명령 없이 보드가 스스로 낸 값이면 `null` |
| `piSerial` | string | 파이가 붙인다 |
| `usbSlot` | string | 파이가 붙인다 |
| `serialCode` | string | 보드 시리얼. 파이가 붙인다 |
| `payload.cpuPct` | number \| null | CPU(%) |
| `payload.memPct` | number \| null | 메모리(%) |
| `payload.fps` | number \| null | 추론 FPS. 시작 전에는 null |
| `payload.tempC` | number \| null | 온도(℃) |
| `payload.powerW` | number \| null | 전력(W). 센서가 없으면 null |
| `payload.errorRate` | number \| null | 실패 비율(%). 정확도가 아니다 |
| `payload.uart` | object | ESP32만. 보드가 UART로 낸 JSON 한 줄 |

```json
{
  "type": "report",
  "requestId": "job-123",
  "piSerial": "10000000abcd1234",
  "usbSlot": "usb-FTDI_FT232R_A1B2-if00",
  "serialCode": "A1B2",
  "payload": {
    "cpuPct": null,
    "memPct": null,
    "fps": null,
    "tempC": null,
    "powerW": null,
    "errorRate": null
  }
}
```

스프링이 이 메시지를 받은 시각을 `metric_sample.sampled_at`에 적는다.

### BoriException

상태: 구현됨. `command`가 실패하면 보낸다. 접수 단계의 거절뿐 아니라 파일을 받다가, 보드에 넣다가 난 실패도 모두 이 메시지다. 실패한 `command`에는 `report`를 보내지 않는다.

방향: 파이 → 스프링

| 필드 | 타입 | 설명 |
|------|------|------|
| `type` | `"BoriException"` | |
| `piSerial` | string | 파이 시리얼 |
| `usbSlot` | string \| null | 대상 칸. 메시지를 읽지 못했으면 `null` |
| `requestId` | string \| null | 실패한 `command`의 `requestId`. 없었거나 읽지 못했으면 `null` |
| `code` | string | 실패한 이유. 아래 표 중 하나 |
| `message` | string \| null | 사람이 읽을 설명 |

파이가 일하는 순서대로 적었다. 처음 걸린 이유 하나만 보낸다. "보드의 모델 상태"가 "알 수 없음"이면 `m` 명령으로 다시 확인해야 한다.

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

코드는 보드 기종이 늘면 함께 늘어난다. 스프링은 모르는 코드도 실패로 처리해야 한다.

```json
{
  "type": "BoriException",
  "piSerial": "10000000abcd1234",
  "usbSlot": "usb-FTDI_FT232R_A1B2-if00",
  "requestId": "job-123",
  "code": "UNKNOWN_PORT",
  "message": "파이가 모르는 usbSlot 입니다."
}
```

상한(MB):

| 항목 | 값 |
|------|----|
| 파일 크기 상한 | 100MB. 환경 변수 `ARTIFACT_MAX_BYTES`로 바꿈 |

---

## 환경 변수

| 이름 | 필수 | 설명 |
|------|------|------|
| `SPRING_WS_URL` | 예 | 스프링 WebSocket 주소. 없으면 소켓을 열지 않는다 |
| `PI_SERIAL_CODE` | 아니오 | 개발 머신에서만 파이 시리얼을 대신 넣는다. 파이에서는 장치 시리얼을 읽는다 |
