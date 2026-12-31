import { describe, expect, it } from "vitest";
import type { ModelMetadata, ParamDef } from "../model/types";
import { paramsForModel } from "./visibility";

describe("paramsForModel", () => {
  it("keeps compatible fields and drops hidden settings and unsupported choices", () => {
    const model = {
      id: "model",
      maxOutputTokens: 1024,
      capabilities: { reasoning: true },
    } as ModelMetadata;
    const schema: ParamDef[] = [
      { name: "temperature", label: "", type: "number", advanced: false, hide: { capability: ["reasoning"] } },
      { name: "max_completion_tokens", label: "", type: "number", advanced: false },
      {
        name: "reasoning_effort",
        label: "",
        type: "select",
        advanced: false,
        options: [{ value: "high", label: "", hide: { modelName: ["model"] } }],
      },
      { name: "top_p", label: "", type: "number", advanced: false },
    ];
    const params = { temperature: 0.7, max_completion_tokens: 2048, reasoning_effort: "high", top_p: 0 };

    expect(paramsForModel(params, schema, model)).toEqual({ top_p: 0 });
    expect(params.temperature).toBe(0.7);
  });
});
