/** Typed calls to the local server. The types come from its OpenAPI description. */
import type { components, paths } from "./schema";

export type Schema = components["schemas"];
export type AppEvent = Schema["AppEvent"];
type ErrorDetail = Schema["ErrorDetail"];

type Method = "get" | "post" | "put" | "patch" | "delete";
type Path = keyof paths;
type Operation<P extends Path, M extends Method> = NonNullable<paths[P][M]>;
/** Only the methods that this address really has. */
type MethodOf<P extends Path> = {
  [M in Method]: undefined extends paths[P][M] ? never : M;
}[Method];

type JsonOf<T> = T extends { content: { "application/json": infer Body } } ? Body : undefined;
type Answer<Op> = Op extends { responses: { 200: infer Good } } ? JsonOf<Good> : undefined;
type BodyOf<Op> = Op extends { requestBody: { content: { "application/json": infer Body } } }
  ? Body
  : never;
type PathValues<Op> = Op extends { parameters: { path: infer Values } } ? Values : never;

type QueryValues<Op> = Op extends { parameters: { query?: infer Values } } ? Values : never;

type Options<Op> = ([BodyOf<Op>] extends [never] ? { body?: never } : { body: BodyOf<Op> }) &
  ([PathValues<Op>] extends [never] ? { path?: never } : { path: PathValues<Op> }) &
  ([QueryValues<Op>] extends [never] ? { query?: never } : { query?: QueryValues<Op> });
type Rest<Op> = object extends Options<Op> ? [options?: Options<Op>] : [options: Options<Op>];

export class ApiError extends Error {
  readonly code: string;
  readonly retryable: boolean;
  readonly fields: ErrorDetail["fields"];
  /** The newest version, when an old one was changed. */
  readonly latest: ErrorDetail["latest"];

  constructor(detail: ErrorDetail) {
    super(detail.message);
    this.code = detail.code;
    this.retryable = detail.retryable;
    this.fields = detail.fields;
    this.latest = detail.latest;
  }
}

/** Shown when the server does not answer at all. The words are in copy.ts. */
export const OFFLINE = "offline";

const STORED_TOKEN = "session";

/**
 * The window opens with the token after "#". Take it out of the address at once, and keep it
 * for this window only, so that loading the page again still works.
 */
function takeToken(): string {
  const given = new URLSearchParams(window.location.hash.slice(1)).get("token");
  if (given) {
    sessionStorage.setItem(STORED_TOKEN, given);
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
  }
  return given ?? sessionStorage.getItem(STORED_TOKEN) ?? "";
}

let token: string | null = null;

/** Call this before anything reads the address. */
export function startSession(): void {
  token = takeToken();
}

export function authorization(): Record<string, string> {
  token ??= takeToken();
  return { Authorization: `Bearer ${token}` };
}

function isErrorBody(value: unknown): value is Schema["ErrorBody"] {
  return typeof value === "object" && value !== null && "error" in value;
}

export async function send(path: string, init: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      headers: { ...authorization(), ...(init.headers as Record<string, string> | undefined) },
    });
  } catch {
    throw new ApiError({ code: OFFLINE, message: "", retryable: true, fields: [] });
  }
  if (response.ok) {
    return response;
  }
  const body: unknown = await response.json().catch(() => null);
  throw new ApiError(
    isErrorBody(body)
      ? body.error
      : { code: "unexpected", message: "", retryable: true, fields: [] },
  );
}

export async function api<P extends Path, M extends MethodOf<P>>(
  method: M,
  path: P,
  ...rest: Rest<Operation<P, M>>
): Promise<Answer<Operation<P, M>>> {
  const options = rest[0] as
    | {
        body?: unknown;
        path?: Record<string, string | number>;
        query?: Record<string, string | number | null | undefined>;
      }
    | undefined;
  const address = path.replace(/\{(\w+)\}/g, (_, name: string) =>
    encodeURIComponent(String(options?.path?.[name] ?? "")),
  );
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries(options?.query ?? {})) {
    if (value !== null && value !== undefined && value !== "") {
      query.set(name, String(value));
    }
  }
  const init: RequestInit = { method: method.toUpperCase() };
  if (options?.body !== undefined) {
    init.body = JSON.stringify(options.body);
    init.headers = { "Content-Type": "application/json" };
  }
  const response = await send(query.size ? `${address}?${query.toString()}` : address, init);
  return (await response.json()) as Answer<Operation<P, M>>;
}

/** The file is the body itself. Headers only allow plain letters, so the name is encoded. */
export async function uploadResume(file: File): Promise<Schema["ProfileInfo"]> {
  const response = await send("/api/profile/upload", {
    method: "POST",
    body: file,
    headers: {
      "Content-Type": "application/octet-stream",
      "X-File-Name": encodeURIComponent(file.name),
    },
  });
  return (await response.json()) as Schema["ProfileInfo"];
}
