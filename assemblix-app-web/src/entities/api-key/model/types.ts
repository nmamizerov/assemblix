/**
 * What a key may do. `run` — only run published agents and voice agents and read
 * the result of a run (the default). `manage` — full API access to the project
 * (MCP server, trusted automation).
 */
export type ApiKeyType = "run" | "manage";

/**
 * How far a key reaches. `project` — one project (the default). `organization` —
 * a run-only key for every project of the organization, including future ones.
 */
export type ApiKeyScope = "project" | "organization";

export type ApiKey = {
  id: string;
  name: string;
  prefix: string;
  keyType: ApiKeyType;
  scope: ApiKeyScope;
  isActive: boolean;
  lastUsedAt: string | null;
  requestCount: number;
  createdAt: string;
  updatedAt: string;
};

export type ApiKeyWithSecret = {
  id: string;
  name: string;
  apiKey: string;
  prefix: string;
  keyType: ApiKeyType;
  scope: ApiKeyScope;
  createdAt: string;
};

export type CreateApiKeyRequest = {
  name: string;
  keyType: ApiKeyType;
  /** Defaults to "project" on the server. */
  scope?: ApiKeyScope;
};

export type GetApiKeysResponse = {
  keys: ApiKey[];
  total: number;
};
