import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { LongVideoComposer } from "./LongVideoComposer";

it("creates a two-minute plan from five-second segments", async () => {
  const submit = vi.fn().mockResolvedValue(undefined);
  render(
    <LongVideoComposer
      disabled={false}
      image={{ id: "picture", name: "image.png", width: 512, height: 512, deleted: false }}
      imageInput={<span>首帧输入</span>}
      onSubmit={submit}
    />,
  );
  fireEvent.change(screen.getByLabelText("共用动作描述"), {
    target: { value: "The woman looks at the camera." },
  });
  fireEvent.change(screen.getByLabelText("目标时长"), { target: { value: "120" } });
  fireEvent.click(screen.getByRole("button", { name: "生成分段长视频" }));
  expect(submit).toHaveBeenCalledOnce();
  const value = submit.mock.calls[0][0];
  expect(value.workflow).toBe("long_video");
  expect(value.segments).toHaveLength(24);
  expect(value.segments[23].seconds).toBe(5);
  expect(value.target_id).toBe("picture");
});

it("requires all shot descriptions when an explicit storyboard is provided", () => {
  render(
    <LongVideoComposer
      disabled={false}
      image={{ id: "picture", name: "image.png", width: 512, height: 512, deleted: false }}
      imageInput={null}
      onSubmit={vi.fn()}
    />,
  );
  fireEvent.change(screen.getByLabelText("逐段分镜描述"), { target: { value: "Only one shot" } });
  expect(screen.getByRole("button", { name: "生成分段长视频" })).toBeDisabled();
});
