from pydantic import BaseModel, Field, SecretStr
from typing import Literal

Language = Literal['auto','af','am','ar','as','az','ba','be','bg','bn','bo','br','bs','ca','cs','cy','da','de','el','en','es','et','eu','fa','fi','fo','fr','gl','gu','ha','haw','he','hi','hr','ht','hu','hy','id','is','it','ja','jw','ka','kk','km','kn','ko','la','lb','ln','lo','lt','lv','mg','mi','mk','ml','mn','mr','ms','mt','my','ne','nl','nn','no','oc','pa','pl','ps','pt','ro','ru','sa','sd','si','sk','sl','sn','so','sq','sr','su','sv','sw','ta','te','tg','th','tk','tl','tr','tt','uk','ur','uz','vi','yi','yo','zh','yue']

class LanguageRequest(BaseModel):
    language: Language

class ReviewSettings(BaseModel):
    review_provider: Literal["ollama", "openai", "deepseek"] = "ollama"
    review_model: str | None = None
    openai_model: str = "gpt-4.1-mini"
    deepseek_model: str = "deepseek-flash"
    openai_api_key: SecretStr | None = Field(default=None, exclude=True)
    deepseek_api_key: SecretStr | None = Field(default=None, exclude=True)

    def review_config(self, fallback_model, saved=None):
        if self.review_provider == "ollama":
            return ("ollama", (self.review_model or fallback_model).strip(), "")
        provider = self.review_provider
        key = getattr(self, provider + "_api_key")
        if key is None and saved is not None:
            key = getattr(saved, provider + "_api_key")
        return (provider, getattr(self, provider + "_model").strip(), key.get_secret_value().strip() if key else "")


class AudioFilterSettings(BaseModel):
    rumble: bool = False
    hum_hz: Literal[0,50,60] = 0
    denoise: bool = False
    normalize: bool = False

    @property
    def enabled(self):return self.rumble or bool(self.hum_hz) or self.denoise or self.normalize

class Settings(ReviewSettings):
    audio_filters: AudioFilterSettings = Field(default_factory=AudioFilterSettings)
    transcription_engine: Literal["cpu","mlx"] = "cpu"
    language: Language = "he"
    transcription_model: Literal["hebrew","hebrew_large","multilingual"] = "hebrew_large"
    accurate_transcription: bool = True
    clean_fragments: bool = True
    transcription_topic: str = Field(default="", max_length=160)
    transcription_vocabulary: str = Field(default="", max_length=1200)
    input_device: int | None = None
    chunk_seconds: int = Field(default=120, ge=5, le=120)
    speaker_labels: bool = True
    live_speakers: bool = True
    retain_audio_for_debug: bool = False
