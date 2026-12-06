# L2 동작 명세 (L1 전달용)

- 대상: L1(스프링) 개발자
- 기준 규격: `Bori_1Layer_Server` `develop` 7328f11 의 `docs/protocol/l1-l2-websocket.md`
- L2 구현: `Bori_2Layer_Server` `main` bd7e55b, `app/api/ws/relay_session.py`
- 작성일: 2026-12-01

이 문서는 규격을 다시 적지 않는다. **규격에 없거나, 규격과 다르거나, L1이 알고 있어야 하는 L2의 실제 동작**만 적는다.

## 1. 지금 상태

| 구간 | 실제 스프링으로 확인 | 가짜 스프링 테스트 |
|---|---|---|
| 토큰 접속, `hello` → `hello_ack` | 확인 | 통과 |
| `ping`, 끊김 후 재접속 | 확인 | 통과 |
| `deploy` ~ `session_ended` | **아직 못 돌림** | 통과 |

막힌 이유는 하나다. 스프링이 보드 `5CD2000899`를 `hello_ack.unknownBoards`로 돌려준다. **관리자 화면에서 이 보드를 MCU로 등록해 주면** 바로 배포를 받을 수 있다.

지원 보드는 **ESP32**(`tflm_runtime`, 모델 파티션 `0x200000` / 2MB, 펌웨어 58964e0 실기 확인)와 **STM32**(ST-LINK 로 쓰는 6종, 보드가 알려 준 `board_id` 로 모델 칸을 찾는다)다.

## 2. 연결

| 항목 | L2 동작 |
|---|---|
| 헤더 | `Authorization: Bearer <토큰>` |
| `hello.agentVersion` | `"0.2.0"` |
| `hello.piSerial` | 파이의 실제 시리얼. 지금 파이는 `.env` 로 `10000000a1b2c3d4` 를 보내도록 덮어써 두었다 (실제 값은 `c3580265c2d2d2da`) |
| `boards[].serialCode` | USB 장치 이름의 마지막 토막. 예: `5CD2000899` |
| `boards[].usbSlot` | `USB-1` 같은 번호가 아니라 **USB 장치 이름 전체**. 예: `usb-1a86_USB_Single_Serial_5CD2000899-if00` |
| `runningSessions` | 실행 중인 세션과 **배포 중인 세션 모두**. 정리 중(`stop` 받은 뒤)인 세션은 뺀다 |
| 재접속 | 1·2·4·8·16·30초. `hello_ack` 를 받으면 1초로 돌아간다 |
| `ping` | `hello_ack.pingIntervalSec` 간격. `hello_ack` 전에는 보내지 않는다 |
| 보드 감시 | 1초마다 USB 를 살핀다. 파이 하나에 보드는 최대 5개 |

- L2 는 `hello_ack` 를 받기 전에는 `hello` 말고 아무것도 보내지 않는다.
- WebSocket 라이브러리의 ping 프레임도 20초마다 나간다. 무시하면 된다.

### 보드 사양 (`info`)

보드가 꽂히면 L2 는 보드에 `m` 을 한 번 물어 사양을 알아내고, `board_attached` 를 `info` 와 함께 다시 보낸다. 다음 `hello` 의 `boards[]` 에도 들어간다. 세션이 그 보드를 쓰는 동안에는 묻지 않고, 답이 없으면 30초 뒤 다시 묻는다.

```json
{ "serialCode": "066FFF575285514867145826", "usbSlot": "usb-STMicroelectronics_STM32_STLink_066FFF575285514867145826-if02",
  "info": { "boardId": "stm32f469i_disco", "chip": "STM32F469NI", "firmwareId": "tflm_runtime", "modelFormat": "BTF1", "modelRegionBytes": 1572864 } }
```

## 3. `deploy` 를 받았을 때

| 검사 | 실패 시 L2 의 답 (`replyTo` = deploy 의 `id`) |
|---|---|
| `sessionId`(정수), `serialCode`, `model.transferId` 가 있는가 | `error` `INVALID_PAYLOAD` |
| 그 시리얼의 보드가 지금 꽂혀 있는가 | `error` `BOARD_NOT_FOUND` |
| 그 보드에서 다른 세션이 돌고 있는가 | `error` `BOARD_BUSY` |

- L2 가 읽는 필드는 `sessionId`, `serialCode`, `model.transferId`, `model.path` 뿐이다. `boardType`, `source`, `name`, `format` 은 보지 않는다.
- 예외: 앞 세션이 `stop` 을 받고 정리 중이면 `BOARD_BUSY` 로 거절하지 않고 받아 둔다. 앞 세션이 끝난 뒤에 설치를 시작한다.
- 지원하지 않는 보드는 `deploy` 단계에서 거절하지 않고 `install` `failed` 로 보고한다.

## 4. 파일 받기

- 조각은 `seq` 0 부터 **순서대로** 와야 한다. 하나라도 건너뛰면 `MISSING_CHUNK`.
- **바이너리 프레임 하나는 1MiB 를 넘으면 안 된다.** 넘으면 L2 쪽 라이브러리가 연결을 끊는다. 지금 조각 크기 256KiB 는 문제없다.
- 파일 전체 크기 한도는 100MB. 넘으면 `DISK_FULL`.
- 같은 `transferId` 로 `file_begin` 을 다시 보내면 처음부터 다시 받는다 (재전송).
- 모르는 `transferId` 의 `file_end` 에는 `ok: false`, `MISSING_CHUNK` 로 답한다.

`file_ack.error` 는 규격의 네 가지만 쓴다: `SHA256_MISMATCH`, `SIZE_MISMATCH`, `MISSING_CHUNK`, `DISK_FULL`.

## 5. 설치와 실행

`file_ack ok` 뒤에 `deploy_progress` 가 이 순서로 간다.

```
transfer done → install started → install done → run started → run done
```

| 단계 | L2 가 하는 일 | 걸리는 시간 (실기) |
|---|---|---|
| `install` | zip 에서 `<path>/bori.yaml` 을 읽고 `firmware` 파일을 꺼내 BTF1 검증 → 보드 펌웨어 확인 → 모델 파티션에 쓰기 → 재부팅 후 체크섬 확인 | 5~21초 (3KB~1.3MB). 한도 약 4분 |
| `run` | 추론을 한 번 돌려 본다 | 1초 이내 |

- 보드에 이미 같은 모델이 올라가 있으면 쓰지 않는다. 이때 `install` 은 0.1초에 끝난다.
- 모델을 쓰는 도중에는 `stop` 이 와도 멈추지 않는다. 쓰기가 끝난 뒤에 세션을 끝낸다.
- 그 사이 같은 보드에 다음 `deploy` 가 오면 앞의 쓰기가 끝날 때까지 기다린다. 기다리는 동안 `transfer` `started` 에 `"보드가 이전 작업을 마무리하는 중입니다."` 를 담아 보낸다 (실기 최대 약 40초).

### `bori.yaml` 읽는 규칙

- `model.path` 가 `""` 이면 zip 최상위 폴더, 아니면 그 아래 `<path>/bori.yaml`.
- 한 줄에 `키: 값` 하나인 평평한 형식만 읽는다. 중첩이나 목록은 읽지 않는다.
- `firmware` 를 쓰고, 없으면 `model` 을 쓴다. 경로는 `bori.yaml` 이 있는 폴더 기준이다.
- 파일은 저장소 안에 있어야 하고 2MB 이하여야 한다.
- 파일은 **BTF1 모델 패키지**여야 한다. 펌웨어 이미지나 MLP1 패키지는 거절한다.

### 실패했을 때

실패하면 두 메시지가 이어서 간다.

```
deploy_progress { step, state: "failed", message: "<이유> (<코드>)" }
session_ended   { reason: "failed", error: "<이유> (<코드>)", summary: {...} }
```

`message` 끝의 괄호 안 코드는 다음 중 하나다. 화면에는 `message` 를 그대로 보여 주면 된다.

| 단계 | 코드 | 뜻 |
|---|---|---|
| install | `INVALID_PACKAGE` | `bori.yaml` 없음, `firmware` 항목 없음, 파일 없음, BTF1 아님, 손상 |
| install | `UNSUPPORTED_FORMAT` | MLP1 패키지 |
| install | `MODEL_OVERSIZE` | 모델 파티션(2MB)보다 큼 |
| install | `FIRMWARE_MISMATCH` | 보드 펌웨어가 `tflm_runtime` 이 아님 |
| install | `BOARD_SILENT` | 보드가 응답하지 않음 |
| install | `FLASH_FAILED` / `FLASH_TIMEOUT` / `ESPTOOL_MISSING` | 쓰기 실패 |
| install | `BOOT_CHECK_FAILED` | 쓴 뒤 보드가 그 모델로 올라오지 않음 |
| install | `MODEL_LOAD_FAILED` | 보드가 모델을 불러오지 못함 (지원하지 않는 연산, 메모리 부족 등) |
| run | `MODEL_NOT_LOADED` / `INVOKE_FAILED` / `UART_FAILED` | 추론 실패 |
| install | `BOARD_NOT_SUPPORTED` | 모델 칸 위치를 모르는 STM32 보드, 브리지 보드 |
| install | (코드 없음) | L2 에 어댑터가 없는 기종 (Jetson, SBC) |

`install` 이 쓰기 도중 실패하면 보드의 모델 상태를 장담할 수 없다. 다음 배포가 성공하면 정상으로 돌아온다.

## 6. 실행 중

`run done` 뒤의 순서는 이렇다.

1. 첫 `metric` 1개 (`accuracyPct: null`)
2. `serial_log` `"정확도를 재는 중입니다…"`
3. 정확도 평가 1회. **이 동안 `metric` 이 오지 않는다.** 모델에 따라 1초 미만~약 30초 (`mlperf_kws_dscnn_int8` 은 28초)
4. `serial_log` `"정확도: 92.22 %"` 또는 `"정확도: 잴 수 없는 모델"`
5. 이후 `metricIntervalMs` 마다 추론 1회 → `metric` 1개 + `serial_log` 1줄

| `metric` 필드 | 값 |
|---|---|
| `fps` | `1,000,000 / 추론 시간(µs)`. 연속 처리량이 아니라 추론 한 번의 역수다 |
| `latencyMs` | 추론 한 번에 걸린 시간 |
| `accuracyPct` | 3번에서 잰 값이 세션 내내 같은 값으로 간다. 평가 샘플이 없는 모델이면 `null` |
| `memPct` | 보드 힙 사용률 |
| `cpuPct`, `tempC`, `powerW` | 항상 `null` |

- 실제 간격은 `metricIntervalMs` + 추론 시간이다. 추론이 150ms 인 모델이면 약 1.15초마다 온다.
- 연결이 끊긴 동안의 샘플은 최대 60개까지 모았다가 다음 `metric` 하나에 담아 보낸다.
- `serial_log` 한 줄의 모양: `infer #12 · 154.274 ms · yes 0.996094`
- 추론이 연속 3번 실패하면 `session_ended` `failed` 를 보내고 끝낸다.

## 7. 종료

| 상황 | L2 의 답 |
|---|---|
| 실행 중 `stop` | `session_ended`, `reason` 은 받은 값 그대로 |
| 파일 받는 중 `stop` | 곧바로 `session_ended` (`inferenceCount: 0`, `avgFps: null`) |
| 모르는 `sessionId` 의 `stop` | `error` `SESSION_NOT_FOUND` (`replyTo` = stop 의 `id`) |
| 실행 중 보드가 뽑힘 | `board_detached` 다음에 `session_ended` `failed`, `error: "보드가 뽑혔습니다."` |

- `summary` 는 항상 들어간다: `inferenceCount`(추론 횟수), `avgFps`(평균, 없으면 `null`), `avgAccuracyPct`(잰 값, 없으면 `null`).
- `session_ended` 는 보드와 하던 일이 끝난 뒤에 간다. 정확도 평가 중이었다면 최대 약 30초, 모델을 쓰는 중이었다면 쓰기가 끝날 때까지 늦는다.

## 8. 끊겼을 때

- 세션은 파이에서 계속 돈다. 다시 붙으면 `hello.runningSessions` 에 담긴다.
- `deploy_progress`, `file_ack`, `session_ended` 는 버리지 않고 최대 50개까지 들고 있다가 `hello_ack` 직후에 보낸다.
- `metric` 은 6장대로 모아 보내고, `serial_log`, `board_attached`, `board_detached` 는 버린다 (`hello` 가 전체 상태를 다시 알린다).
- **L2 프로세스가 재시작되면 세션을 잊는다.** `runningSessions` 가 비어서 가므로 L1 이 그 세션을 `failed` 로 끝내게 된다.

## 9. 규격과 다른 점

| 규격 | L2 |
|---|---|
| `board_detached.reason` 에 `no_response` | `unplugged` 만 보낸다. 꽂혀 있는데 응답이 없는 경우는 감지하지 않는다 |
| `stop` 을 받으면 보드에서 학생 파일을 지운다 | 지우지 않는다. 모델 칸이 하나라서 다음 배포가 덮어쓸 때까지 남는다 |
| `metric` 1초마다 | 추론 시간만큼 늦고, 정확도 평가 중에는 비어 있다 |
| JETSON, SBC | 지원하지 않는다. `install` `failed` 로 보고한다 |
| `usbSlot` 예시 `USB-1` | USB 장치 이름 전체가 간다 |

## 10. L1 에 확인을 부탁하는 것

1. 보드 `5CD2000899` 를 MCU 로 등록.
2. `usbSlot` 이 긴 문자열(약 45자)이어도 DB 칸과 화면이 괜찮은지.
3. 정확도 평가 동안 최대 30초쯤 `metric` 이 없어도 화면이 실패로 보지 않는지.
4. `stop` 뒤 같은 보드로 곧바로 다음 `deploy` 를 보낼 때, 앞 세션의 `session_ended` 가 늦게 와도 문제없는지.
5. 9장의 "학생 파일을 지우지 않는다"를 받아들일 수 있는지. 지워야 한다면 모델 칸을 비우는 동작을 추가해야 한다.
