import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { MediaInput } from "./MediaInput";

it.each(["image", "audio", "video"] as const)("%s 输入统一选择、资产入口和禁用行为", (media) => {
  const onUpload = vi.fn();
  const onPick = vi.fn();
  const { rerender } = render(
    <MediaInput
      id="asset"
      label="输入素材"
      media={media}
      value={null}
      onUpload={onUpload}
      onPick={onPick}
    />,
  );
  const file = new File(["test"], "asset.bin");
  const input = screen.getByLabelText("输入素材", { selector: "input" });
  fireEvent.change(input, { target: { files: [file] } });
  expect(onUpload).toHaveBeenCalledWith(file);
  expect(input).toHaveValue("");
  fireEvent.click(screen.getByRole("button", { name: "从资产库选择输入素材" }));
  expect(onPick).toHaveBeenCalledOnce();
  rerender(
    <MediaInput
      id="asset"
      label="输入素材"
      media={media}
      disabled
      value={null}
      onUpload={onUpload}
      onPick={onPick}
    />,
  );
  expect(input).toBeDisabled();
  expect(screen.getByRole("button", { name: "从资产库选择输入素材" })).toBeDisabled();
});
