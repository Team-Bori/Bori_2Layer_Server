# CLAUDE.md — Bori 2Layer (L2)

이 파일은 이 저장소에서 일하는 AI 에이전트(Claude Code)를 위한 인수인계 문서다. 사용자와는 **한국어**로 대화한다.

## 1. 프로젝트 한 줄 요약

교내 보드 클라우딩 서비스 "Bori"의 **2번째 계층(L2)**. 라즈베리파이에서 도는 중계 서버로,
스프링(L1)이 내린 `command`를 받아 파일/모델을 USB로 연결된 보드(L3)에 넣고, 보드가 낸 측정값을 `report`로 스프링에 올린다.

```
L1 Spring ──(WebSocket, 파이가 먼저 접속)── L2 이 저장소 (Raspberry Pi) ──(USB UART)── L3 ESP32 보드
```

**이 저장소에서 사용자의 책임 범위는 L2 완성이다.** `mock/layer1`(가짜 L1)과 그 화면은 L2를 시연·검증하려고 만든 도구일 뿐이다.
L1(스프링)과 L3(ESP32 펌웨어, 별도 저장소 `Team-Bori/Bori_ESP32`)는 우리가 고치지 않는다. 계약은 `docs/api.md`다.

## 2. 기술 스택

| 영역 | 내용 |
|------|------|
| L2 서버 | Python 3, FastAPI, uvicorn, `websockets`(클라이언트로 스프링에 접속), pydantic v2 / pydantic-settings, python-dotenv |
| 모델 올리기 | `esptool`(서브프로세스로 호출). 파이에는 `~/esptool-venv/bin/esptool`이 이미 있다 |
| 테스트 | 표준 `unittest` (pytest 아님) |
| Mock L1 | Node.js (`ws` 하나만 의존). 정적 화면은 프레임워크 없이 순수 HTML/CSS/JS |
| 보드 | ESP32 + CH9102(`1a86 USB Single Serial`), 펌웨어 `tflm_runtime`(TFLite Micro), UART 115200 8N1 |
| 배포 | systemd 서비스 `bori` (파이). 개발 맥에서 tarball을 만들어 파이가 `curl`로 받는 방식 |

## 3. 디렉터리 구조

```
main.py                     FastAPI 진입점. lifespan에서 스프링 세션 태스크를 띄운다 (uvicorn :8000, /docs 에 Swagger)
app/
  api/
    openapi.py              Swagger에 WebSocket 메시지 스키마를 보여 주기 위한 문서 생성
    uart/                   보드 UART 프로토콜 v2
      presentation.py         한 글자 명령 인코딩 / JSON 한 줄 디코딩
      schema/                 info, inference, bench, eval, error, memory 응답 스키마
    ws/
      spring_session.py       스프링 소켓 접속·재접속(끊기면 3초 뒤) 루프, 하위 태스크 관리
      init_connect.py         접속 직후/USB 변경 시 initConnect 전송, 포트 감시
      command.py              command 수신 처리(on_command). 어떤 예외도 소켓을 죽이면 안 된다
      report.py               주기적으로 보드 report를 읽어 스프링으로 전송
      ws_connection.py        소켓 보조
  board/                    단말 어댑터 (FinalBoard 상속 + register)
    final_board.py            BoardJob, FinalBoard 추상 클래스, board_for(usb_slot)
    uart_runtime.py           UartRuntimeBoard: 한 글자 명령 보드 공통(측정·정확도·패키지 꺼내기·오류 변환)
    esp32.py                  Esp32Board: 쓰기만 esptool 로 (그 외는 UartRuntimeBoard)
    stm32.py                  Stm32Board: 쓰기만 openocd + ST-LINK 로. 기종은 보드가 m 으로 알려 준 board_id
    raspberry_pi3.py, unspecified.py
  core/                     config(.env), pi_serial, PortRegistry(최대 5포트), usb_scan
  schema/messages.py        InitConnect / Command / BoriException / Report (camelCase alias)
  service/
    command.py                command 검증 → 다운로드 → sha256 검증 → board.deliver
    artifact.py               HTTP 다운로드(타임아웃 30초) + 해시/크기 검증
    uart_exchange.py          UART 한 글자 명령 한 번 실행하고 JSON 한 줄 응답 받기
    model_flash.py            BTF1 패키지 검증 + esptool 쓰기 + 부팅 후 체크섬 확인
    stm32_flash.py            STM32 보드별 모델 칸 배치표 + MLP1 검증 + openocd 쓰기
    report.py, usb_link.py
docs/api.md                 L1↔L2↔L3 계약 문서 (이 파일이 기준)
models/                     BTF1 모델 패키지 8종 + catalog.json (Bori_ESP32에서 가져옴, *.bin은 binary)
mock/layer1/                가짜 L1 (Node). 아래 6장 참고
tests/                      unittest 183개
```

## 4. 자주 쓰는 명령

```bash
# L2 테스트 (전체). 샌드박스에서는 시리얼/소켓 때문에 권한이 필요할 수 있다
.venv/bin/python -m unittest discover -s tests -t .

# L2 개발 서버 (.env의 SPRING_WS_URL이 가짜 L1을 가리킨다)
.venv/bin/python main.py

# 가짜 L1 + 시연 화면 (포트 8080). Node 22 이상 필요 (zlib.crc32 사용)
cd mock/layer1 && node server.js        # http://<맥 IP>:8080
```

- `.env`는 git에 올리지 않는다. 형식은 `.env.example`.
- 가짜 L1 화면은 정적 파일을 요청마다 읽으므로 `public/*` 수정은 새로고침만 하면 된다. `server.js`/`user_models.js` 수정은 서버 재시작이 필요하다 (재시작하면 파이 소켓이 끊겼다 3초 뒤 다시 붙는다).

## 5. 핵심 동작과 데이터 흐름

1. 파이가 `SPRING_WS_URL`로 접속 → 즉시 `initConnect`(piSerial + 꽂힌 USB 포트 목록). USB가 바뀔 때마다 다시 보낸다.
2. 스프링이 `command` 전송: `requestId`, `serialCode`, `usbSlot`, `payload{artifactUrl, sha256, size, exec}`. `requestId`는 파이가 해석하지 않고 답(`report`/`BoriException`)에 그대로 돌려준다.
3. L2 검증: 형식(`INVALID_COMMAND`), 칸 존재/시리얼 일치(`UNKNOWN_PORT`), 포트 온라인(`PORT_CLOSED`), 크기 범위(`OVERSIZE`) → 실패 시 `BoriException`.
4. `artifactUrl`을 받아(`DOWNLOAD_FAILED`) sha256/size 검증(`HASH_MISMATCH`) → `board_for(usbSlot).deliver(BoardJob)`.
5. **`exec`는 L2가 해석하지 않는다.** `Esp32Board`만 본다.
   - `{"kind":"esp32Uart","command":"m|i|b|a|l|p"}` → UART 한 글자 명령 실행, 응답 JSON을 report로.
   - 그 외 kind(권장 `{"kind":"esp32Model","modelId":"..."}`) → artifact(BTF1 패키지)를 모델 칸에 쓴다.
6. `deliver`가 report payload를 돌려주면 `handle_command`가 `requestId`를 붙인 `report`로 만들고 `on_command`가 곧바로 보낸다. 보드가 스스로 내는 값은 `watch_reports`가 주기적으로 보낸다(`requestId: null`).
7. report payload: `{cpuPct, memPct, fps, tempC, powerW, errorRate, uart:<보드 JSON 그대로>}`. 파이는 값을 바꾸지 않는다. 못 재면 `null`(0으로 채우지 않는다).
8. **`command` 하나에는 답이 하나다: 성공이면 `report`, 실패면 `BoriException`.** 실패는 조용히 버리지 않는다. 보드 어댑터는 실패를 `BoardFailure(code, message)`로 던지고 `handle_command`가 `BoriException{requestId, code, message}`로 바꾼다.
   `code`(`app/schema/messages.py`의 `ExceptionCode`): 접수 `UNKNOWN_PORT`, `PORT_CLOSED`, `OVERSIZE`, `INVALID_COMMAND` / 파일 `DOWNLOAD_FAILED`, `HASH_MISMATCH` / 보드 `BOARD_NOT_SUPPORTED`, `INVALID_PACKAGE`, `UNSUPPORTED_FORMAT`(MLP1), `MODEL_OVERSIZE`, `FIRMWARE_MISMATCH`, `BOARD_SILENT`, `ESPTOOL_MISSING`, `FLASH_FAILED`, `FLASH_TIMEOUT`, `BOOT_CHECK_FAILED`, `MODEL_LOAD_FAILED`, `UART_FAILED`, `MODEL_NOT_LOADED`, `NO_EVAL_SAMPLES`, `INVOKE_FAILED`, `DEPLOY_FAILED`.
   `model_flash.py`의 `ModelFlashError.code`는 소문자 그대로이고 `Esp32Board`가 대문자로 바꾼다(`oversize`만 `MODEL_OVERSIZE`).

### 모델 올리기 (`app/service/model_flash.py`)

- BTF1 헤더 64바이트(`"<4sHHII32sBBHIfI"`), crc32는 `data[16:total]`. 이 crc32가 곧 `info.model.checksum`이다.
- 모델 칸: 오프셋 `0x200000`, 2MB, **슬롯 하나**(새 모델이 기존 모델을 덮어쓴다).
- 순서: 패키지 검증 → `m`으로 펌웨어(`tflm_runtime`) 확인 → 체크섬이 같으면 쓰지 않음 → `esptool --chip esp32 -p <dev> -b 921600 write_flash --flash_mode dio --flash_size detect 0x200000 <file>` → 3초 대기 후 `m`을 반복 호출해 같은 체크섬이 올라왔는지 확인(최대 20초).
- 부팅 후 `info.model.loaded == false`이면 `load_error`(`unsupported_op`, `arena_alloc_failed` 등)를 `model_load_failed`로 즉시 보고한다.
- 근거 문서: `Team-Bori/Bori_ESP32`의 `docs/PROTOCOL_v2.md`(UART 명령·응답·오류 코드), `docs/PACKAGE_FORMAT.md`, `docs/USER_MODEL_GUIDE.md`, `rpi/common.sh`(`flash_image`).

## 6. Mock L1 (`mock/layer1`) — 시연/검증용

- `server.js`: 파이 소켓(`/`)과 화면 소켓(`/ui`)을 받는 가짜 스프링. 화면 → `op:"command"` 를 파이에 그대로 전달.
  서버→화면 메시지: `snapshot`(meta 포함), `connections`, `event`, `clear`, `models`.
- 화면(`public/`): 보드 선택(여러 보드/여러 파이) → **모델 선택**(접이식 목록, 기본 7종 + 내가 추가한 모델) → 작업(보드 확인 `m`/추론 `i`/속도 `b`/정확도 `a`) → 결과/추이 그래프/기록. 개발자 보기에서 원본 메시지 확인.
- 모델 카탈로그는 저장소 `models/catalog.json`을 읽어 `model-<id>` 아티팩트로 서빙한다. MLP1 모델은 목록에서 제외(보드 펌웨어가 읽지 못함).
- **내 모델 추가**: 파일 업로드(`POST /api/models/upload`, 2MB 제한) 또는 GitHub 링크(`POST /api/models/github`; 파일/저장소/`tree`/릴리스 링크). 저장소 링크면 `default_model.bin` 후보를 찾아 고르게 한다. 추가 전에 `user_models.js`가 BTF1을 검증한다. 추가한 모델은 `mock/layer1/uploads/`(gitignore)에 저장되어 재시작 후에도 남는다. GitHub 비인증 호출은 시간당 한도가 있어 막히면 `GITHUB_TOKEN` 환경변수를 쓴다.
- 실행 기록은 브라우저 `localStorage`(`bori-demo-runs`)에 보드·모델별로 저장. 그래프는 "지금 올라간 모델" 기준으로만 그린다.
- 사용자 모델은 기본 모델과 `model_id`가 같을 수 있어서 화면은 **체크섬을 먼저** 비교해 같은 모델인지 판단한다.

## 7. 코딩 규칙 (기존 코드에서 따른 것들)

- 주석·로그·사용자에게 보이는 문구는 **한국어**, 식별자는 영어. 주석은 "왜"만 짧게 쓴다.
- 커밋 메시지는 영어 한 문장, 마침표로 끝낸다 (예: `Show the WebSocket messages in Swagger.`).
- 스프링과 주고받는 JSON 필드는 **camelCase**. pydantic 모델은 `Field(alias=...)` + `populate_by_name=True`, 출력은 `model_dump_json(by_alias=True)`.
- 새 보드 기종은 `FinalBoard`를 상속해 `matches/deliver`를 구현하고 `register`한다. 기종 분기는 `app/board/` 안에서만 한다.
- 외부 입출력(다운로드, USB, 서브프로세스)은 함수 인자로 주입 가능하게 만든다(`runner`, `sleep`, `clock`, `waiter` 등). 테스트가 실제 보드/네트워크 없이 돈다.
- 실패는 삼키지 않는다: 로그를 남기고 `BoriException`(계약 안의 코드 + `message`)으로 올린다. 보드 어댑터 안에서는 `BoardFailure`를 던진다. 단, **`on_command` 경로의 예외는 절대 소켓 루프를 죽이면 안 된다**(죽으면 연결이 끊겨 3초 뒤 재접속).
- 테스트는 `unittest`. 새 동작에는 테스트를 같이 추가한다 (현재 183개 통과). 실제 카탈로그 패키지를 파싱하는 테스트가 있으니 `models/`를 건드리면 같이 돌려 볼 것.
- 프론트(`mock/layer1/public`)는 빌드 도구 없이 순수 JS. DOM은 `el(tag, attrs, children)` 헬퍼로 만들고 `renderAll()`로 다시 그린다. 새 UI 상태는 `state`에 두고 `render*`에서 읽는다.

## 8. 지금까지 한 일 (이번 작업 라인)

1. **보드 정보(`m`) 누르면 연결이 끊겼다 다시 붙는 문제 해결.** 원인은 두 가지였다: 브라우저를 `127.0.0.1`로 열면 `artifactUrl`도 loopback이 되어 파이가 자기 자신을 가리킴 + 다운로드 실패 예외가 `on_command`를 빠져나와 소켓 루프 종료. 수정: mock이 loopback URL을 파이가 닿을 수 있는 주소로 바꿔 줌(`reachableArtifactUrl`), L2는 다운로드 실패를 잡아 로그만 남김(`command.py`), `on_command` 전체를 try/except로 감쌈, 다운로드 타임아웃 30초. 회귀 테스트 추가.
2. **시연 화면을 실제 학생용 UI로 재작성**하고 실제 ESP32(CH9102)에서 `m/i/b/a` 동작 확인.
3. **다중 보드 선택 화면**(여러 파이·여러 보드, 연결 끊김/미지원 표시) 구현·확인.
4. **모델 선택 + L2 `place_model` 구현**: 카탈로그 7종 UI, `model_flash.py` + `Esp32Board.place_model`, 단위 테스트.
5. **내 모델 추가(파일 업로드, GitHub 프로젝트)**, 업로드 모델 영속화, 명확한 에러 메시지(LFS 포인터/HTML/tflite 그대로/MLP1/손상 파일), 보드 로드 실패(`load_error`) 즉시 보고.
6. **모델 선택 UI를 접이식으로** 정리(너무 부산하다는 피드백): 평소엔 한 줄, 누르면 목록, 고르면 접힘. "내 모델 추가"도 접힘.
7. 문서: `docs/api.md`에 `exec` 두 종류와 오류 코드 추가, `.env.example`/`requirements.txt`(`esptool`) 갱신.

8. **L1 규약 정리**(`docs/l1-l2-ws-contract.md`)와 그에 따른 변경: `requestId` 왕복, `BoriException` 코드 3개 → 19개 + `message`, 조용한 실패 제거(파일 받기 실패·해시 불일치·형식 오류·미지원 보드도 `BoriException`). 오류를 report의 `uart.type:"error"`로 올리던 방식은 없앴다. mock 화면도 새 형식에 맞췄다(예전 L2의 소문자 오류 report도 계속 읽는다).

9. **ESP32 범위 마무리**(범위는 ESP32만, 사용자 확정 2026-11-26): 펌웨어 `PROTOCOL_v2.md`에 맞춰 `l`(labels)/`p`(periodic) 응답 스키마 추가, 보드가 명령을 거절하면(`model_not_loaded`, `no_eval_samples`, `invoke_failed`) 시간 초과를 기다리지 않고 바로 `BoriException`(`MODEL_NOT_LOADED`/`NO_EVAL_SAMPLES`/`INVOKE_FAILED`), 소켓이 끊긴 동안의 답을 `Outbox`(`spring_session.py`, 최근 20개)에 두었다가 재접속 후 `initConnect` 다음에 전송. `README.md` 작성.

10. **실기 검증 완료 (2026-11-28, 파이 `mySystem` + ESP32 CH9102 `5CD2000899`, 펌웨어 `tflm_runtime` 58964e0).** 맥에서 SSH로 파이에 새 코드를 올리고 가짜 L1을 통해 실제 보드에 명령을 보냈다.
    - UART 명령 `m/i/b/a/l/p` 전부 정상.
    - 모델 올리기: `sine_regression`(3KB) 5초, `cnn_mnist_int8`(169KB) 7초, `mlperf_kws_dscnn_int8`(144KB) 7초, `person_detection_int8`(863KB) 15초, `anomaly_ae_int8`(1.3MB) 21초. 올린 뒤 추론·속도·정확도까지 정상. 같은 모델을 다시 보내면 쓰지 않고 0.1초에 끝난다.
    - 실패 경로: `HASH_MISMATCH`(해시/크기), `UNKNOWN_PORT`(시리얼/칸), `DOWNLOAD_FAILED`(404), `INVALID_PACKAGE` 확인. 실패 뒤 보드 모델은 그대로.
    - 모델을 쓰는 도중 가짜 L1을 껐다 켜도 쓰기는 끝까지 진행됐고, 재접속 후 `initConnect` 다음에 그 답(`requestId` 포함)이 왔다.
    - 실기에서 찾아 고친 것: 포트를 여는 순간 보드에 잡음 한 글자가 들어가 `unknown_command` error 가 먼저 온다. 이것을 명령의 답으로 보면 안 된다(`uart_exchange.py`의 `_COMMAND_ERRORS`에서 제외).
    - 시연 화면도 브라우저에서 새 형식으로 동작 확인.

검증 상태: L2 단위 테스트 116개 통과(맥, 파이 양쪽). 실제 보드에서 UART 명령 6종과 모델 올리기 5종을 확인했다.
아직 실기에서 못 본 것: 보드가 모델을 불러오지 못하는 경우(`MODEL_LOAD_FAILED`, 지원하지 않는 op의 사용자 모델), 쓰기 도중 USB가 뽑히는 경우, 보드 거절 코드(`MODEL_NOT_LOADED`, `NO_EVAL_SAMPLES`).

11. **실제 스프링 규격으로 전환 (2026-11-30).** L1(`Team-Bori/Bori_1Layer_Server`, `develop`)은 우리가 넘긴 `command`/`report` 규약이 아니라 자기 규격(`docs/protocol/l1-l2-websocket.md`)으로 구현돼 있었다. 사용자 지시로 L2를 그쪽에 맞췄다.
    - `app/api/ws/relay_session.py`(`RelayAgent`): `Authorization: Bearer` 접속 → `hello`/`hello_ack` → 10초마다 `ping` → `board_attached`/`board_detached` → `deploy` + `file_begin`/바이너리 조각/`file_end` → `file_ack` → `deploy_progress`(transfer/install/run) → 1초마다 `metric` + `serial_log` → `stop` → `session_ended`. 재접속은 1·2·4…최대 30초.
    - 파일은 HTTP가 아니라 WebSocket 조각으로 온다(`app/service/file_transfer.py`). 내용은 GitHub 저장소 zip이고 `deploy.model.path` 폴더(빈 문자열이면 최상위)의 `bori.yaml`에서 `firmware`(없으면 `model`)가 가리키는 파일을 그 폴더 기준으로 꺼낸다(`app/service/model_archive.py`). **ESP32에서는 그 파일이 BTF1 모델 패키지여야 하고 모델 칸에만 쓴다. 펌웨어 이미지는 쓰지 않는다.**
    - 보드 어댑터에 `install`/`sample`/`evaluate`가 생겼다(`FinalBoard` 기본은 `BoardNotReady`). ESP32는 설치 후 `i` 한 번으로 실행을 확인하고, `a`로 정확도를 한 번 잰 뒤 `i`를 주기적으로 돌려 `metric`을 보낸다.
    - `.env`: `SPRING_WS_TOKEN`, `SPRING_PROTOCOL`(`relay` 기본 / `legacy`는 `mock/layer1`용 예전 규격), 스프링에 등록된 시리얼이 따로 있으면 `PI_SERIAL_CODE`.
    - 파이에 배포해 실제 스프링(`ws://10.24.182.159:8081/ws/l2`)과 `hello_ack`까지 확인. **`deploy` 이후는 실제 스프링으로 아직 못 돌려 봤다**(보드 `5CD2000899`가 스프링에 미등록, `bori.yaml`이 있는 모델 저장소 필요). 단위 테스트는 가짜 스프링으로 전 구간을 본다(전체 140개).
    - `docs/api.md`, `docs/l1-l2-ws-contract.md`, `mock/layer1`은 예전 규격 그대로다. 실제 기준은 L1 저장소의 규격 문서다.

12. **STM32 보드 지원 (2026-12-01~02).** STM32 파트가 준 `Bori_STM32_RPi` 묶음(`Bori_STM32/rpi/` 스크립트, `boards.conf`)의 절차를 옮겼다. 그 묶음은 저장소에 넣지 않았다(사용자 `~/Downloads/Bori_STM32_RPi`).
    - STM32 펌웨어는 ESP32 와 같은 시리얼 규약이다. 공통 부분을 `UartRuntimeBoard` 로 올리고 `Esp32Board`/`Stm32Board` 는 `_exchange`(명령 주고받기)와 `_write_model`(모델 쓰기)만 다르다. 새 MCU 계열은 이 둘만 구현하면 된다.
    - ST-LINK 가 달린 보드는 by-id 이름이 전부 같아서 이름으로는 기종을 모른다. `m` 응답의 `board.board_id` 로 `stm32_flash.LAYOUTS`(모델 칸 주소·크기·TFLM 여부)를 찾는다.
    - 쓰기: `openocd -f interface/stlink-dap.cfg -c "adapter serial <by-id 의 시리얼>" -f target/<계열>.cfg -c "program {파일} <모델 칸 주소> verify reset exit"`. **ST-LINK 시리얼이 없으면 쓰지 않는다**(여러 보드가 꽂혀 있으면 다른 보드에 쓴다). 파이에 `openocd` 0.12 가 있다.
    - 쓰기 전 거절: TFLM 보드에 MLP1 / F103 에 BTF1 → `UNSUPPORTED_FORMAT`, 그 보드의 모델 칸보다 큼 → `MODEL_OVERSIZE`, 배치표에 없는 `board_id` 나 브리지 보드(F407VE, F411E-DISCO, F4-Discovery, dragon F103VC: by-id 의 ST-LINK 가 그 보드 것이 아님) → `BOARD_NOT_SUPPORTED`.
    - 실기에서 찾은 것: 쉬다가 포트를 처음 열면 ST-LINK 에 쌓인 로그 때문에 첫 답이 깨지거나 `EAGAIN` 이 난다 → `Stm32Board._exchange` 가 한 번 다시 보낸다(`p` 는 토글이라 재시도하지 않는다). 펌웨어에 없는 명령은 보드가 `unknown_command` + `got '<글자>'` 로 답하는데, 우리가 보낸 글자면 시간 초과를 기다리지 않고 바로 실패로 올린다(`a` 가 없는 `mlp` 펌웨어의 정확도는 `None`).
    - 실기 검증(파이 + STM32F469I-DISCO `tflm_runtime` v2, NUCLEO-F103RB `mlp` v1, ESP32 동시 연결): F469 에 `sine_regression` 6.5초, `cnn_mnist_int8` 9.7초, `anomaly_ae_int8`(1.3MB) 40초, 같은 모델 재전송은 쓰지 않음. 실제 스프링 규격 흐름(가짜 스프링)도 F469 에서 설치 → 실행 → 정확도 → 지표 → 중지까지 확인. F103RB 는 측정과 BTF1 거절만 확인(MLP1 모델이 하나뿐이라 실제 쓰기는 못 봤다).
    - 안 옮긴 것: 반납 초기화(`reset_board.sh`), 전체 테스트 파일 실행(`run-test`), 펌웨어 굽기. 보드 크기에 맞는 축소 패키지(`package_256k.bin` 등)를 고르는 것은 L1 몫이다.
    - `mock/layer1` 화면도 STM32 를 고를 수 있게 했다(`SUPPORTED_KINDS`).

13. **실제 L1 코드로 끝에서 끝까지 (2026-12-06).** 팀 스프링 서버가 네트워크에 없어서 L1(`Team-Bori/Bori_1Layer_Server`)을 맥에 띄워 돌렸다. L1 쪽 수정은 L1 저장소의 **`demo` 브랜치**에 올렸다(`develop` 에서 갈라짐, PR 은 아직 안 엶). 정리: `docs/l1-pr-plan.md` "진행 상황".
    - L1 `demo`: 보드 사양 `info` 저장(Flyway V7), 끝난 세션의 늦은 `deploy_progress` 무시, 학생 모델 크기는 **링크한 폴더**를 받아 L1 이 재고 형식은 `bori.yaml` 의 `format` 을 읽음(학생 입력 없음), GitHub 링크 거절 문구, 학생 시연 화면 `/demo`(L1 이 정적 파일로 제공, `docs/demo.md`).
    - L2: 보드에 명령 글자를 쓸 때 `EAGAIN` 이면 1초까지 다시 씀(ESP32 배포가 `BOARD_SILENT` 로 실패하던 원인), 꽂힌 보드에 `m` 으로 사양을 물어 `hello`/`board_attached` 에 `info` 로 실음(세션이 쓰는 보드는 묻지 않음), 앞 세션의 모델 쓰기를 기다리는 동안 `transfer started` + "보드가 이전 작업을 마무리하는 중입니다.", STM32 동시 쓰기를 위해 openocd 디버그 포트를 끔, L2 QA 의 L2·L3·L4(다운로드 상한, 6번째 포트 경고, 줄바꿈 없는 덩어리).
    - 실기 확인(로컬 L1 + 파이 + 보드): STM32F469·F103 배포와 거절, ESP32 GitHub 링크 배포(46 fps, 99.5%), 링크 실패 4종, 폴더 크기 한도, 대기열(학생 4명: N/2, 가득 참, 차례 알림, 끼어들기 거절, 취소), 15분 유휴 자동 종료, 설치 중 취소와 기다림 안내, 파이 재시작 복구, `/qa` 계약 10개.
    - 로컬 L1 띄우는 법: `docs/demo.md`. Homebrew Postgres(5433, `bori`), `ADMIN_EMAIL`/`ADMIN_PASSWORD`, `SERVER_PORT=8081 ./gradlew bootRun`. 파이 등록 `POST /api/admin/pis` 로 받은 토큰을 파이 `.env` 의 `SPRING_WS_TOKEN` 에. **L1 테스트는 반드시 `DB_NAME=bori_test`** 로 돌린다(같은 DB 면 테스트가 모든 보드를 오프라인으로 만든다).

## 9. 결정한 것과 이유

| 결정 | 이유 |
|------|------|
| `exec`를 L2가 해석하지 않고 보드 어댑터에 위임 | 계약상 L2는 중계자. 기종별 차이는 `FinalBoard` 안에 가둬야 L1/다른 보드에 영향이 없다 |
| 모델 올리기 kind는 `esp32Model`, 그 외 kind도 모델 올리기로 처리 | L1이 kind 이름을 몰라도 artifact만 주면 동작하도록 관대하게. UART 명령만 명시적으로 구분 |
| 실패는 모두 `BoriException`, 코드는 이유별로 나눔 | 사용자 결정(2026-11-26). 스프링이 `code`만 보고 분기할 수 있고, 성공(`report`)과 실패가 메시지 종류로 갈린다. 예전에는 report의 `uart.type:"error"`로 올렸다. **L1 확인 필요** |
| `command.requestId`를 답에 그대로 돌려줌 | 사용자 결정(2026-11-26). 명령과 답을 잇는 필드가 없어 칸 이름과 순서로만 짝을 맞춰야 했다 |
| 조용한 실패 없음 | 사용자 결정(2026-11-26). 파일 받기 실패 등이 로그에만 남아 스프링이 시간 초과로만 알 수 있었다 |
| 체크섬이 같으면 플래시 생략 | 플래시 수명 보호 + 시간 절약(20초 → 1초). 올린 뒤 같은 체크섬을 boot check로 증명 |
| MLP1 모델 거절(`unsupported_format`) | 보드 펌웨어가 `tflm_runtime`이라 BTF1만 읽는다. `mlp` 펌웨어는 다른 이미지 |
| 모델을 L1(mock)이 받고 검증, L2는 `artifactUrl`만 받음 | 명세상 L2는 URL로 파일을 받는 구조. GitHub 링크 해석/업로드/목록 관리는 L1의 책임이라 mock에 둠. L2도 쓰기 전에 다시 검증한다(이중 안전) |
| esptool은 서브프로세스로 호출 | `rpi/common.sh`의 검증된 플래시 인자를 그대로 재현. 탐색 순서: `ESPTOOL_BIN` → PATH → `python -m esptool` → `~/esptool-venv/bin/esptool` |
| 보드가 시리얼 포트를 계속 붙잡지 않음 | esptool이 같은 포트를 열어야 해서. UART 명령은 매번 열고 닫는다 |
| 화면은 체크섬 우선으로 모델 식별 | 사용자 모델이 기본 모델과 같은 `model_id`일 수 있음 |
| 그래프는 현재 모델 기준만 | 모델이 바뀌면 지연 시간 단위/범위가 달라져 섞으면 의미가 없다 |
| 쓰다 실패하면 화면이 "알 수 없음" | 플래시 도중 실패하면 보드의 현재 모델을 확신할 수 없다. 쓰기 전에 거절된 경우(검증 실패 등)는 이전 모델이 그대로라고 본다 |
| STM32 기종을 USB 이름이 아니라 보드의 `board_id` 로 정함 | ST-LINK 이름은 모든 보드가 같다. 배치표를 L2 가 갖고 있어야 잘못된 주소에 쓰지 않는다 |
| ST-LINK 시리얼 없이는 쓰지 않고, 브리지 보드는 거절 | openocd 는 시리얼이 없으면 아무 ST-LINK 나 잡는다. 브리지 보드는 by-id 의 ST-LINK 가 브리지 Nucleo 것이라 그대로 구우면 다른 칩에 쓴다 |
| 보드 사양은 L2 가 꽂힐 때 한 번 묻고 기억, 세션 중에는 묻지 않음 | 시리얼 포트는 한 번에 하나만 열 수 있다. 세션의 `i` 와 겹치면 지표가 실패한다 |
| 학생 모델 크기는 저장소 전체가 아니라 링크한 폴더로 판별 | GitHub 은 폴더만 내려받을 수 없어 저장소 전체를 받는다. 데이터셋 등이 같이 있으면 모델이 작아도 거절됐다 |
| 테스트는 pytest 대신 unittest | 기존 프로젝트가 그렇게 짜여 있고 의존성을 늘리지 않으려고 |

## 10. 남은 할 일 (우선순위 순)

1. (완료, 8장 10번) 파이 재배포와 실기 검증.
2. 실기에서 남은 확인: 지원하지 않는 op를 쓰는 사용자 모델(`MODEL_LOAD_FAILED`), 쓰기 도중 USB 분리, 모델이 없는 보드에 `i`/`a`. 서비스 계정 권한(`dialout`)·esptool 실행·부팅 대기 시간(3초 + 최대 20초)·쓰기 중 소켓 유지는 문제없음을 확인했다.
3. **L1(스프링) 팀과 합의**: `exec` 형식(`esp32Uart`/`esp32Model`), `requestId`와 늘어난 `BoriException` 코드(L2는 구현 완료, `docs/l1-l2-ws-contract.md` 11장), 지표 계산(`errorRate`)의 의미, 사용자 모델 업로드/GitHub 링크 처리와 아티팩트 호스팅을 어디서 하는지.
4. 시연용 L1 을 어디서 돌릴지 정하기. 지금은 맥의 임시 폴더라 재부팅하면 L1·DB 가 사라진다. 파이 `.env` 는 그 맥(`ws://10.182.198.192:8081/ws/l2`)을 가리킨다.
4-1. L1 `demo` → `develop` PR, 대여 예약·승인 흐름(L1 도메인 변경, L1 담당 합의), DDAS 로그인, Pi 5 SSH 셸(동료의 L3 계정·동의 필요, 이더넷 직결 추천 — 대화 기록 참고).
5. 정확도 평가 `a`의 화면 타임아웃은 70초. 카탈로그 모델은 최대 약 33초지만, 샘플이 많은 사용자 모델은 초과할 수 있다. 필요하면 패키지의 `eval_samples`(info의 `model.eval_samples`)로 동적 계산.
6. 보드 모델 칸이 1개라 동시에 여러 학생이 같은 보드에 올리는 상황은 L1의 예약/세션 책임이다. L2에 보드별 직렬 처리(락)를 넣을지 검토.
7. 보드가 5초마다 스스로 내는 `metrics`(펌웨어 `PROTOCOL_v2.md`)는 아직 스프링으로 올리지 않는다. `decode_line`이 `metrics`를 버리고, `ReportReader`는 파일 크기로 새 줄을 찾아서 실제 시리얼 장치(크기 0)에서는 아무것도 읽지 못한다. 실시간 모니터링이 필요하면 포트를 계속 열어 두는 리더를 따로 만들어야 하고, 그때는 esptool·UART 명령과 포트를 나눠 쓰는 순서를 정해야 한다.
8. `mlp`(MLP1) 모델이 필요하면 `mlp` 펌웨어 보드 지원을 별도 `FinalBoard`/모드로 설계해야 한다 (현재는 의도적으로 미지원).
9. mock L1(`server.js`, `user_models.js`)에는 자동 테스트가 없다. 업로드/GitHub 파서는 테스트를 붙일 만하다.

## 11. 주의할 점

- **`docs/api.md`가 계약이다.** L1 개발자용 상세 설명은 `docs/l1-l2-ws-contract.md`이고 둘은 같은 내용을 유지해야 한다. L1/L3와 맞물리는 필드명·코드를 바꾸면 안 된다. 바꿔야 하면 사용자에게 먼저 물어볼 것.
- `BoriException.code`는 `ExceptionCode`(`Literal`)에 있는 값만 허용된다. 코드를 더하면 `docs/api.md`, `docs/l1-l2-ws-contract.md`, mock 화면의 `ERROR_TITLES`를 같이 고칠 것.
- 하드웨어 위험: 플래시 쓰기는 보드를 되돌리기 어렵게 만들 수 있다. 쓰기 전 검증(`parse_package`, 펌웨어 확인)을 우회하는 변경을 하지 말 것. 파티션 표가 옛 버전(0x1E0000/128KB)인 보드는 모델만 새 위치(0x200000)에 써도 동작하지 않는다 — 펌웨어부터 다시 써야 한다.
- 시리얼 포트는 한 번에 하나의 프로세스만 연다. UART 명령과 esptool을 동시에 실행하면 안 된다.
- 파이가 닿을 수 없는 `artifactUrl`(loopback 등)은 조용히 실패하기 쉽다. 새 경로를 만들면 파이 관점에서 URL이 닿는지 확인.
- 개발 맥 IP와 파이 IP는 네트워크마다 바뀐다(2026-11-28 핫스팟에서는 맥 `10.24.182.192`, 파이 `10.24.182.64`; 2026-12-06 에는 맥 `10.182.198.192`, 파이 `10.182.198.64`; 파이는 `mysystem.local`로도 찾을 수 있다). 파이: 사용자 `gyuhan`, 경로 `/home/gyuhan/Bori`, systemd `bori`. 네트워크가 바뀌면 파이의 `.env`(`SPRING_WS_URL`)를 새 맥 IP로 고치고 서비스를 재시작해야 한다. 파이에 `~/Bori-backup-before-1128.tgz`(이전 코드)와 `~/Bori/.env.before-1128`이 있다. 코드에 하드코딩하지 말 것(배포 스크립트 임시 파일에만 있다).
- `.env`, `mock/layer1/uploads/`, `node_modules/`, `.venv/`는 커밋 금지(이미 `.gitignore`). `*.bin`은 `.gitattributes`에서 binary이며 **Git LFS를 쓰지 말 것**(사용자 모델 가이드가 LFS 포인터를 거절한다).
- `anomaly_ae_int8` 모델은 비상업(CC BY-NC-SA) 데이터로 학습됐다. 화면에 경고가 있으니 유지.
- Node 22 미만에서는 `zlib.crc32`가 없어 `mock/layer1`이 동작하지 않는다.
- 테스트를 샌드박스에서 돌리면 소켓/시리얼 권한 때문에 실패할 수 있다. 권한을 올려서 실행할 것.
- 브라우저 `localStorage` 기록 형식을 바꾸면 이전 기록이 깨진다. `loadHistory()`에서 이전 기록을 마이그레이션하는 방식을 유지할 것(모델 칸이 없던 기록은 `mlperf_kws_dscnn_int8`로 간주).
- 에이전트 환경에서 원격 배포/배포용 파일 생성 명령은 자동 승인에서 막힐 수 있다. 사용자 승인을 받고 진행할 것. 파이에서 실행하는 명령은 사용자가 직접 실행한다.

## 12. 파이 배포 절차 (현재 방식)

두 가지 방법이 있다. (1) 맥에서 SSH로 바로 올리기: `tar czf - ./app ./tests ./docs ./README.md ./main.py ./requirements.txt ./models | ssh gyuhan@<파이> 'cd ~/Bori && tar xzf -'` 후 `sudo systemctl restart bori` (2026-11-28에 쓴 방법, 비밀번호 인증). (2) 아래처럼 tarball과 스크립트를 `/tmp`에 두고 `python3 -m http.server 9999 --directory /tmp --bind 0.0.0.0`로 서빙해 파이가 받아 가기.

```bash
cd <저장소 루트>
tar czf /tmp/bori-l2-deploy.tgz --exclude='__pycache__' --exclude='*.pyc' --exclude='.venv' \
  --exclude='mock' --exclude='.git' --exclude='node_modules' --exclude='.env' \
  ./app ./requirements.txt ./tests ./models ./docs ./README.md ./.gitignore ./.gitattributes ./.env.example ./main.py
tar tzf /tmp/bori-l2-deploy.tgz | rg 'model_flash|esp32.py'     # 포함 확인
```

`/tmp/pi-deploy-bori.sh`(파이에서 실행): `/home/gyuhan/Bori`로 이동 → tarball을 `curl`로 받아 풀기 → `grep`으로 최신 코드(`MODEL_OFFSET` 등) 확인 → esptool 존재 확인 → `sudo systemctl restart bori`.
파이에서 사용자가 실행: `curl -fsSL http://<맥 IP>:9999/pi-deploy-bori.sh | bash`. 끝에 `deploy ok`가 나와야 한다. `.env`는 tarball에 넣지 않으므로 파이의 기존 `.env`가 유지된다.
