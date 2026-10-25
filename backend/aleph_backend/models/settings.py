from pydantic import BaseModel, Field
class Settings(BaseModel):
    input_device: int | None = None
    chunk_seconds: int = Field(default=30, ge=5, le=60)
    speaker_labels: bool = True
    retain_audio_for_debug: bool = False
