import { describe, expect, it } from "vitest";

import { ApiClientError } from "@/lib/api";
import { cn } from "@/lib/utils/cn";

describe("cn", () => {
  it("合并冲突的 tailwind class，后写覆盖先写", () => {
    expect(cn("px-2 py-1", "px-4")).toBe("py-1 px-4");
  });

  it("忽略 falsy 条件类名", () => {
    expect(cn("a", false, undefined, "b")).toBe("a b");
  });
});

describe("ApiClientError", () => {
  it("透传后端错误码、状态与 details", () => {
    const error = new ApiClientError("INCOMPATIBLE_SNAPSHOT", "快照基于旧版本", 409, {
      run_id: "run_1",
    });
    expect(error).toBeInstanceOf(Error);
    expect(error.code).toBe("INCOMPATIBLE_SNAPSHOT");
    expect(error.status).toBe(409);
    expect(error.details).toEqual({ run_id: "run_1" });
    expect(error.message).toBe("快照基于旧版本");
  });

  it("网络失败用 status 0 与 NETWORK_ERROR 表达", () => {
    const error = new ApiClientError("NETWORK_ERROR", "无法连接后端", 0);
    expect(error.status).toBe(0);
    expect(error.details).toBeUndefined();
  });
});
