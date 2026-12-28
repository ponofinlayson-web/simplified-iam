export class ApiError extends Error {
  readonly status: number;
  /** Machine-readable code from the backend when it sent one (e.g. ``self_review_requires_override``). */
  readonly code: string | undefined;
  /** The parsed response body (e.g. a 409 ``violations`` list on a policy conflict). */
  readonly body: unknown;

  constructor(status: number, message: string, code?: string, body?: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.body = body;
  }
}

export type Query = Record<string, string | number | boolean | null | undefined>;

function buildUrl(path: string, query?: Query): string {
  if (!query) return path;
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null && value !== '') params.set(key, String(value));
  }
  const encoded = params.toString();
  return encoded ? `${path}?${encoded}` : path;
}

async function parseBody(response: Response): Promise<unknown> {
  if (response.status === 204) return null;
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return text;
  }
}

function detailOf(body: unknown, fallback: string): string {
  if (body && typeof body === 'object' && 'detail' in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) {
      return detail
        .map((item) => {
          if (item && typeof item === 'object' && 'msg' in item) {
            const field = 'loc' in item ? `${(item as { loc: unknown[] }).loc.join('.')}: ` : '';
            return `${field}${(item as { msg: string }).msg}`;
          }
          return String(item);
        })
        .join('; ');
    }
  }
  return fallback;
}

async function request<T>(method: string, path: string, options?: { query?: Query; body?: unknown; form?: FormData }): Promise<T> {
  const init: RequestInit = {
    method,
    credentials: 'include',
    headers: { Accept: 'application/json' },
  };
  if (options?.body !== undefined) {
    init.headers = { ...init.headers, 'Content-Type': 'application/json' };
    init.body = JSON.stringify(options.body);
  } else if (options?.form) {
    init.body = options.form;
  }
  const response = await fetch(buildUrl(path, options?.query), init);
  const body = await parseBody(response);
  if (!response.ok) {
    throw new ApiError(
      response.status,
      detailOf(body, `${response.status} ${response.statusText}`),
      body && typeof body === 'object' && 'code' in body && typeof (body as { code: unknown }).code === 'string'
        ? (body as { code: string }).code
        : undefined,
      body,
    );
  }
  return body as T;
}

export const api = {
  get: <T>(path: string, query?: Query) => request<T>('GET', path, { query }),
  post: <T>(path: string, body?: unknown) => request<T>('POST', path, { body }),
  put: <T>(path: string, body?: unknown) => request<T>('PUT', path, { body }),
  patch: <T>(path: string, body?: unknown) => request<T>('PATCH', path, { body }),
  delete: <T>(path: string) => request<T>('DELETE', path),
  upload: <T>(path: string, form: FormData) => request<T>('POST', path, { form }),
};
