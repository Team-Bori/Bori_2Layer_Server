# L1 PR 계획 — 빠진 통신 케이스

- 대상: `Team-Bori/Bori_1Layer_Server` `develop` (`797c38c` 기준)
- 근거: 2026-12-06 실기 QA (로컬 L1 + 파이 + STM32F469 / NUCLEO-F103RB, 세션 1~13)
- 방식: 브랜치 → PR. `develop` 에 직접 푸시하지 않는다. 커밋은 L1 형식(`feat:` / `fix:` / `docs:` + 한국어 한 줄).

| PR | 내용 | L1 코드 | L2 변경 | 합의 |
|---|---|---|---|---|
| 1 | 규격 문서에 STM32 반영 | 없음 | 없음 (이미 구현됨) | 불필요 |
| 2 | 끝난 세션의 늦은 메시지를 조용히 받기 | 핸들러 1곳 | 대기 사유 메시지 추가 | 불필요 |
| 3 | 보드 능력 보고 | DB + 핸들러 + 접수 검사 | 꽂힐 때 보드 정보 읽기 | **먼저 필요** |
| 4 | 검증 모델의 크기 한도 분리 | 1곳 | 없음 | L1 담당 결정 |

순서: 1 → 2 → (3 합의) → 3 → 4.

## 진행 상황 (2026-12-06)

PR 을 올리기 전에 **`demo` 브랜치**(`Team-Bori/Bori_1Layer_Server`, `develop` 에서 갈라짐)에 모두 구현하고 실기로 확인했다. `develop` 으로의 PR 은 아직 열지 않았다.

| 계획 | `demo` 에서 한 것 | L2 |
|---|---|---|
| PR 1 | 규격 문서에 STM32 보드 표, 실패 코드, `info`, 크기 규칙 반영 | — |
| PR 2 | `DeployProgressHandler` 가 끝난 세션의 늦은 메시지를 버린다. 단계가 `done` 이 되면 진행 안내를 지운다 (`SessionRuntime`) | 이전 쓰기를 기다릴 때 `transfer started` + 안내 (`25473fc` 이후) |
| PR 3 | `info` 를 `cloud_board.reported_*`(Flyway V7)에 저장, 관리자 목록 `reported`. 접수 검사는 아직 없음 | 보드가 꽂히면 `m` 으로 사양을 물어 `info` 를 보낸다 |
| PR 4 | 보드 한도를 **저장소 전체가 아니라 링크한 폴더 크기**에 적용 (학생 모델만). 다운로드 상한은 `bori.github.fetch-limit-mb`(100) | — |
| 추가 | 학생은 크기·형식을 입력하지 않는다 (폴더 크기는 L1 이 재고, 형식은 `bori.yaml` 의 `format`) | — |
| 추가 | GitHub 링크 거절 문구에 받는 두 형식과 파일 링크 안내 | — |
| 추가 | 시연 화면 `/demo` (학생 흐름 전체, `docs/demo.md`) | — |

L1 테스트 22개 통과 (`DB_NAME=bori_test ./gradlew test`). 아래 각 PR 절은 처음 세운 계획이다. 실제 구현과 다른 곳: PR 4 는 "검증 모델만 고정 상한"에서 "학생 모델은 폴더 크기로 판별"로 바뀌었다.

---

## PR 1 — `docs: MCU 지원 범위에 STM32 반영`

파일: `docs/protocol/l1-l2-websocket.md` 만.

**§5 실패 코드 표**

| 지금 | 바꿈 |
|---|---|
| `UNSUPPORTED_FORMAT` — MLP1 패키지 | 보드와 형식이 맞지 않음 (TFLM 보드에 MLP1, F103 에 BTF1) |
| `MODEL_OVERSIZE` — 모델 칸(2MB)보다 큼 | 그 보드의 모델 칸보다 큼 (보드마다 다름, 아래 표) |
| `ESPTOOL_MISSING` — 파이에 쓰기 도구가 없음 | ESP32 한정. STM32 는 `FLASH_FAILED` 로 온다 |
| `FLASH_TIMEOUT` — 4분 초과 | ESP32 4분, STM32 5분 |
| (코드 없음) — ESP32 가 아닌 보드 | `BOARD_NOT_SUPPORTED` — 모델 칸 위치를 모르는 보드, 브리지 보드. 어댑터가 없는 기종은 지금처럼 코드 없음 |

**§6 "MCU 는 ESP32 만 지원" 문단 → 표로 교체**

| 보드 | 펌웨어 | 패키지 | 모델 칸 |
|---|---|---|---|
| ESP32 | `tflm_runtime` | BTF1 | 2 MB |
| NUCLEO-F767ZI, STM32F469I-DISCO | `tflm_runtime` | BTF1 | 1.5 MB |
| NUCLEO-L476RG, L476G-DISCO | `tflm_runtime` | BTF1 | 640 KB |
| NUCLEO-F446RE | `tflm_runtime` | BTF1 | 256 KB |
| NUCLEO-F103RB | `mlp` | MLP1 | 16 KB |

덧붙일 문장:
- STM32 는 ST-LINK(openocd)로 모델 칸에만 쓴다. 펌웨어는 바꾸지 않는다.
- `mlp` 펌웨어에는 평가 명령이 없어 `accuracyPct` 가 항상 `null` 이다.
- 한 파이에서 여러 보드에 동시에 쓸 수 있다.

---

## PR 2 — `fix: 끝난 세션의 늦은 deploy_progress 를 오류 없이 받는다`

**문제**: 학생이 설치 도중 종료하면 L1 은 세션을 바로 끝내지만 파이는 쓰기를 끝까지 한다. 뒤늦게 온 `deploy_progress` 에 L1 이 `error SESSION_NOT_FOUND` 를 돌려보낸다 (세션 8, 9).

**파일**: `domain/session/relay/DeployProgressHandler.java`

```java
// 지금: 런타임이 없으면 무조건 SESSION_NOT_FOUND
SessionRuntime runtime = runtimeRegistry.get(p.sessionId())
        .filter(rt -> rt.getPiId().equals(connection.getPiId()))
        .orElseThrow(() -> new InvalidRelayPayloadException(SESSION_NOT_FOUND, ...));

// 바꿈: 이 파이의 세션이고 이미 끝났으면 조용히 버린다. 모르는 세션만 오류.
Optional<SessionRuntime> runtime = runtimeRegistry.get(p.sessionId())
        .filter(rt -> rt.getPiId().equals(connection.getPiId()));
if (runtime.isEmpty()) {
    if (isEndedSessionOfThisPi(p.sessionId(), connection.getPiId())) {
        return;
    }
    throw new InvalidRelayPayloadException(SESSION_NOT_FOUND, ...);
}
```

- `isEndedSessionOfThisPi` 는 `SessionEndedHandler` 가 이미 쓰는 소유 확인(`findWithBoard` + 파이 비교)을 그대로 쓴다.
- 테스트: 끝난 세션 → 응답 없음 / 모르는 세션 → `SESSION_NOT_FOUND` / 다른 파이의 세션 → `SESSION_NOT_FOUND`.
- 문서 §5 에 한 줄: "L1 이 끝낸 세션의 `deploy_progress` 는 무시한다."

**같이 가는 L2 변경** (L2 저장소, L1 코드 불필요)

다음 세션이 이전 쓰기를 기다리는 동안 화면이 "전송 중"에서 멈춰 보인다 (프로브 008, 21초). L2 가 기다리기 시작할 때 사유를 보낸다. L1 은 `message` 를 이미 화면에 전달한다.

```json
{"type":"deploy_progress","data":{"sessionId":10,"step":"transfer","state":"started",
 "message":"보드가 이전 작업을 마무리하는 중입니다."}}
```

문서 §5 의 "`transfer` 는 L2 가 `done` 만 보낸다" 를 "기다릴 때는 `started` + 사유를 보낼 수 있다" 로 고친다.

---

## PR 3 — `feat: 보드가 스스로 알린 사양으로 모델을 미리 거른다` (합의 필요)

**문제**: L1 은 보드를 `JETSON / SBC / MCU` 로만 안다. 맞지 않는 모델도 접수되고, 받기·전송까지 한 뒤 설치에서야 실패한다 (세션 5, 12).

**메시지** — `hello.boards[]` 와 `board_attached` 에 선택 필드 `info`. 없으면 지금과 같다.

```json
{"serialCode":"066FFF575285514867145826","usbSlot":"usb-STMicroelectronics_...-if02",
 "info":{"boardId":"stm32f469i_disco","chip":"STM32F469NI","firmwareId":"tflm_runtime",
         "modelFormat":"BTF1","modelRegionBytes":1572864}}
```

**L1 변경**
- `V7__cloud_board_reported_info.sql`: `cloud_board` 에 `reported_board_id`, `reported_chip`, `reported_firmware`, `reported_model_format`, `reported_model_region_bytes` (모두 NULL 허용).
- `RelayPayloads.BoardReport` 에 `info`, `RelayBoardService.attach/handleHello` 가 저장.
- 관리자 보드 목록 응답에 노출 (등록 실수를 눈으로 확인).
- 문서 §4 에 필드 추가, `tools/fake-l2/fake_l2.py` 에 `info` 옵션.
- 접수 검사는 **이 PR 에서 하지 않는다**. 모델 쪽에 형식·크기 정보가 아직 없어서, 정보 수집만 먼저 넣고 검사는 `bori.yaml` 확장 뒤에 한다.

**L2 변경**: 보드가 꽂힐 때 `m` 을 한 번 물어 `info` 를 채운다. 답이 없으면 `info` 없이 보낸다.

**합의할 것**: 필드 이름, 보드가 응답하지 않을 때의 표시, ESP32 의 `boardId` 값.

---

## PR 4 — `fix: 검증 모델은 보드 업로드 한도와 따로 본다` (L1 담당 결정)

**문제**: `ModelArchiveFetcher.fetch(repo, limitMb)` 가 저장소 전체 zip 을 보드의 `upload_limit_mb` 와 비교한다. 관리자가 등록한 검증 모델도 한도가 작으면 전부 실패한다 (세션 1: 한도 2MB, "저장소 크기가 업로드 한도 2 MB를 넘습니다").

**파일**: `domain/session/deploy/DeployService.java`

```java
// 지금
archive = archiveFetcher.fetch(repo, target.limitMb());
// 바꿈: 검증 모델은 고정 상한(L2 가 받는 최대 100MB), 학생 업로드만 보드 한도
int limitMb = "verified".equals(target.source()) ? VERIFIED_FETCH_LIMIT_MB : target.limitMb();
archive = archiveFetcher.fetch(repo, limitMb);
```

문서 §6 의 한도 문장에 "학생 업로드에만 적용" 을 덧붙인다. 규격에 적힌 의도된 동작을 바꾸는 것이라 L1 담당이 원치 않으면 올리지 않는다.

---

## 이번에 다루지 않는 것

- **보드 크기별 패키지 선택** (`package_256k.bin` 등): `bori.yaml` 형식을 바꿔야 해서 ESP32·STM32 파트까지 합의가 필요하다. PR 3 뒤에 다룬다.
- **`wss://`**, 파이 토큰 교체 절차: 운영 배포 때 따로.
- **반납 초기화** (세션이 끝나면 기본 모델로): L2 기능이고 통신 규격 변경은 없다.
