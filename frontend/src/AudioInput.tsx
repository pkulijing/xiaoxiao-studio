import { useState } from "react";
import { AudioReferenceMaker } from "./AudioReferenceMaker";
import type { ImageFile } from "./api";
import { MediaInput, type MediaInputProps } from "./MediaInput";

/** 所有音频素材输入共享录制入口，用途只决定处理规则。 */
export function AudioInput({
  csrf,
  purpose = "source",
  maxSeconds,
  onSelect,
  makeLabel,
  ...props
}: Omit<MediaInputProps, "media"> & {
  csrf: string | null;
  purpose?: "source" | "reference";
  maxSeconds?: number;
  onSelect: (file: ImageFile) => void;
  makeLabel?: string;
}) {
  const [making, setMaking] = useState(false);
  return (
    <>
      <MediaInput
        {...props}
        media="audio"
        accept={
          props.accept ??
          (purpose === "reference" ? ".wav,.mp3,.flac,audio/wav,audio/mpeg,audio/flac" : undefined)
        }
      >
        <button
          type="button"
          disabled={props.disabled || Boolean(props.progress)}
          onClick={() => setMaking(true)}
        >
          {makeLabel ?? (purpose === "source" ? "现场录音" : "制作参考音")}
        </button>
      </MediaInput>
      {making && (
        <AudioReferenceMaker
          csrf={csrf}
          purpose={purpose}
          maxSeconds={maxSeconds}
          onClose={() => setMaking(false)}
          onSelect={(file) => {
            onSelect(file);
            setMaking(false);
          }}
        />
      )}
    </>
  );
}
