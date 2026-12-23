"""Settings shared by the desktop window and the voice pipeline."""
from dataclasses import dataclass

from nova_core.conversation.llm import voice_prompt


@dataclass(frozen=True)
class Config:
    language: str = "it"
    silence_seconds: float = .6
    max_turn_seconds: float = 60
    gpt_stream: bool = True
    verify_voice: bool = False

    def __post_init__(self):
        if not .3 <= self.silence_seconds <= 3:
            raise ValueError("Silence threshold must be between 0.3 and 3 seconds")
        if not 10 <= self.max_turn_seconds <= 300:
            raise ValueError("Maximum turn length must be between 10 and 300 seconds")
        if self.language not in ("it", "en"):
            raise ValueError("Language must be it or en")

    @property
    def prompt(self):
        prompt = voice_prompt(self.language)
        if not self.verify_voice:
            prompt += self.text(
                "\nProfilo fisso Alberto. Puoi chiamarlo Alberto. La verifica vocale è disattivata. "
                "Non dichiarare di aver riconosciuto la voce.",
                "\nThe active profile is Alberto. You may call him Alberto. Voice verification is off. "
                "Do not claim to have recognized the speaker.")
        return prompt

    def text(self, italian, english):
        return italian if self.language == "it" else english
