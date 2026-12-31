import type {
  ModelCapabilities,
  ModelMetadata,
  ParamCondition,
  ParamDef,
  ParamOption,
} from "../model/types";

/**
 * Mirror of the backend `is_param_visible` / `is_option_visible` from
 * `assemblix_api/external/llm/schema_export.py`.
 *
 * Lets the frontend keep one in-memory schema for the provider and toggle
 * fields locally as the user picks different models — without re-fetching
 * `/api/llm/providers/{name}/schema?model=...` on every change.
 */

// Conditions name capabilities in snake_case; the wire carries them camelCased.
const toCamelCase = (name: string) =>
  name.replace(/_([a-z])/g, (_, char: string) => char.toUpperCase());

const matchesCondition = (
  condition: ParamCondition | null | undefined,
  model: ModelMetadata,
): boolean | null => {
  if (!condition) return null;
  const hasCapability = (condition.capability ?? []).length > 0;
  const hasModelName = (condition.modelName ?? []).length > 0;
  if (!hasCapability && !hasModelName) return null;

  if (hasCapability) {
    const capMatch = (condition.capability ?? []).some((cap) =>
      Boolean(model.capabilities[toCamelCase(cap) as keyof ModelCapabilities]),
    );
    if (!capMatch) return false;
  }
  if (hasModelName) {
    if (!(condition.modelName ?? []).includes(model.id)) return false;
  }
  return true;
};

const isVisible = (
  show: ParamCondition | null | undefined,
  hide: ParamCondition | null | undefined,
  model: ModelMetadata | undefined,
): boolean => {
  if (!model) return true;
  const showResult = matchesCondition(show, model);
  if (showResult === false) return false;
  const hideResult = matchesCondition(hide, model);
  if (hideResult === true) return false;
  return true;
};

export const isParamVisible = (
  param: ParamDef,
  model: ModelMetadata | undefined,
): boolean => isVisible(param.show, param.hide, model);

export const isOptionVisible = (
  option: ParamOption,
  model: ModelMetadata | undefined,
): boolean => isVisible(option.show, option.hide, model);

/**
 * Convenience helper: filter a parameter schema down to fields that should
 * render for a specific model.
 */
export const filterVisibleParams = (
  paramSchema: ParamDef[],
  model: ModelMetadata | undefined,
): ParamDef[] => paramSchema.filter((p) => isParamVisible(p, model));

/**
 * Filter the options of a `select`-type parameter down to the ones the
 * picked model actually accepts (e.g. drop `xhigh` on gpt-5.1).
 */
export const filterVisibleOptions = (
  options: ParamOption[] | null | undefined,
  model: ModelMetadata | undefined,
): ParamOption[] =>
  (options ?? []).filter((opt) => isOptionVisible(opt, model));

/** Keep compatible settings when the user changes models within one provider. */
export const paramsForModel = (
  params: Record<string, unknown>,
  schema: ParamDef[],
  model: ModelMetadata | undefined,
): Record<string, unknown> => {
  if (!model) return {};
  const result: Record<string, unknown> = {};
  for (const field of filterVisibleParams(schema, model)) {
    const value = params[field.name];
    if (value === undefined) continue;
    if (field.type === "select") {
      const options = filterVisibleOptions(field.options, model);
      if (!options.some((option) => option.value === value)) continue;
    } else if (field.type === "number") {
      if (typeof value !== "number" || !Number.isFinite(value)) continue;
      if (field.min != null && value < field.min) continue;
      if (field.max != null && value > field.max) continue;
      if (
        ["max_tokens", "max_completion_tokens"].includes(field.name) &&
        value > model.maxOutputTokens
      ) continue;
      if (field.name === "thinking_budget" && value !== -1) {
        if (model.id === "gemini-2.5-pro" ? value < 128 || value > 32768 : value > 24576) continue;
      }
    }
    result[field.name] = value;
  }
  return result;
};
