"""复用现有通话模型与播放协议，只扩展文字源的图片工具。"""

from dotenv import dotenv_values

from minimax.voice_agent_text import VoiceAgentText
from minimax.voice_call_runner import VoiceCallRunner


class VoiceAgentRunner(VoiceCallRunner):
    def bind_images(self, submit, context):
        self.image_submit, self.image_context = submit, context

    def text_source(self):
        return VoiceAgentText(
            dotenv_values(self.root / ".env.local", interpolate=False),
            submit=lambda prompt: self.image_submit(prompt),
            context=lambda: self.image_context(),
        )
