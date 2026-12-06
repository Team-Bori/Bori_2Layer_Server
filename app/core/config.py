from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    spring_ws_url: str = ""
    spring_ws_token: str = ""
    # relay: 실제 스프링(Bori_1Layer_Server) 규격. legacy: mock/layer1 이 쓰는 command/report 규격
    spring_protocol: str = "relay"
    pi_serial_code: str = ""
    usb_by_id_dir: str = "/dev/serial/by-id"
    usb_poll_seconds: float = 1.0
    # 보드가 사양(m)에 답하지 않았을 때 다시 물어보기까지 기다리는 시간
    board_describe_retry_seconds: float = 30.0
    artifact_max_bytes: int = 100 * 1024 * 1024


def get_settings() -> Settings:
    return Settings()
