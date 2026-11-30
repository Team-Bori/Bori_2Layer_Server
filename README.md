# Bori 2Layer (L2)

교내 보드 클라우딩 서비스 "Bori"의 두 번째 계층이다. 라즈베리파이에서 도는 중계 서버로,
스프링(L1)이 내린 `command`를 받아 USB로 연결된 ESP32 보드(L3)에 모델을 올리거나 명령을 실행하고, 그 결과를 스프링에 돌려준다.

```
L1 Spring ──(WebSocket, 파이가 먼저 접속)── L2 이 저장소 (Raspberry Pi) ──(USB UART)── L3 ESP32 보드
```

## 하는 일

- 스프링에 접속해 파이에 꽂힌 보드 목록을 알린다(`initConnect`). USB를 꽂거나 뽑으면 다시 알린다.
- `command`를 받아 파일을 내려받고 해시를 확인한 뒤 보드에 넣는다.
  - 모델 올리기: BTF1 모델 패키지를 보드의 모델 칸에 쓰고, 다시 부팅한 보드가 그 모델을 불러왔는지 확인한다.
  - UART 명령: 보드 확인(`m`), 추론(`i`), 속도 측정(`b`), 정확도 평가(`a`), 라벨 목록(`l`), 주기 측정 켜기/끄기(`p`).
- `command` 하나마다 답을 하나 보낸다. 성공하면 `report`, 실패하면 이유를 담은 `BoriException`이다.

지금 지원하는 보드는 `tflm_runtime` 펌웨어가 올라간 ESP32다.

## 문서

| 문서 | 내용 |
|------|------|
| [docs/api.md](docs/api.md) | 메시지 형식의 기준 문서 |
| [docs/l1-l2-ws-contract.md](docs/l1-l2-ws-contract.md) | 스프링(L1) 개발자용 상세 규약. 순서, 걸리는 시간, 실패 코드, Spring Boot 구현 안내 |
| `http://<파이>:8000/docs` | 실행 중인 서버의 Swagger. 메시지 스키마와 예시 |

보드 펌웨어와 모델 패키지 형식은 별도 저장소 `Team-Bori/Bori_ESP32`에 있다.

## 실행

Python 3.10 이상이 필요하다.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env        # SPRING_WS_URL 을 스프링 주소로 바꾼다
.venv/bin/python main.py    # 포트 8000
```

| 환경 변수 | 필수 | 설명 |
|-----------|------|------|
| `SPRING_WS_URL` | 예 | 스프링 WebSocket 주소. 없으면 소켓을 열지 않는다 |
| `PI_SERIAL_CODE` | 아니오 | 개발 머신에서만 파이 시리얼을 대신 넣는다. 파이에서는 비운다 |
| `USB_BY_ID_DIR` | 아니오 | 보드를 찾는 폴더. 기본값 `/dev/serial/by-id` |
| `USB_POLL_SECONDS` | 아니오 | USB 변화를 확인하는 간격(초). 기본값 1.0 |
| `ARTIFACT_MAX_BYTES` | 아니오 | 받을 파일의 크기 상한. 기본값 100MB |
| `ESPTOOL_BIN` | 아니오 | esptool 경로. 비우면 PATH, `python -m esptool`, `~/esptool-venv/bin/esptool` 순으로 찾는다 |

파이에서는 서비스 계정이 시리얼 장치를 열 수 있어야 한다(`dialout` 그룹). 모델 올리기에는 `esptool`이 필요하다.

## 테스트

```bash
.venv/bin/python -m unittest discover -s tests -t .
```

실제 보드나 스프링 없이 돈다.

## 스프링 없이 써 보기

`mock/layer1`에 가짜 스프링과 시연 화면이 있다. Node 22 이상이 필요하다.

```bash
cd mock/layer1
npm install
node server.js              # http://<이 컴퓨터 IP>:8080
```

L2의 `SPRING_WS_URL`을 `ws://<이 컴퓨터 IP>:8080`으로 두고 실행하면 화면에 보드가 나타난다.
화면에서 보드를 고르고, 모델을 올리고, 보드 확인·추론·속도·정확도를 실행할 수 있다.

## 폴더

```
main.py            진입점
app/api/ws/        스프링 소켓: 접속·재접속, initConnect, command, report
app/api/uart/      보드 UART 명령과 응답 형식
app/board/         보드 기종별 어댑터 (ESP32)
app/service/       command 처리, 파일 받기, 모델 올리기, UART 교환
app/schema/        스프링과 주고받는 메시지
models/            기본 모델 패키지와 목록
mock/layer1/       가짜 스프링과 시연 화면
tests/             단위 테스트
```
