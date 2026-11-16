"""复用现有通话模型与播放协议，只扩展文字源的图片工具。"""

from minimax.chat_history import llm_values
from minimax.voice_agent_text import VoiceAgentText
from minimax.voice_call_runner import VoiceCallRunner


class VoiceAgentRunner(VoiceCallRunner):
    def bind_images(self, submit, context):
        self.image_submit, self.image_context = submit, context

    def text_source(self):
        return VoiceAgentText(
            llm_values(self.repo),
            submit=lambda prompt: self.image_submit(prompt),
            context=lambda: self.image_context(),
        )
