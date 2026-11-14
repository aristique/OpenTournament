export class ApiError extends Error {
  constructor(status, data = {}) {
    super(status >= 500 ? "Сейчас не удалось выполнить действие. Попробуй ещё раз чуть позже."
      : data.message || "Не удалось связаться с сервером. Попробуй ещё раз.");
    this.status = status;
    this.code = data.code || "network_error";
    this.details = data.details || {};
  }
}

// Relative requests keep credentials on this origin. The browser owns the cookie.
export async function request(path, { method = "GET", body, csrf, protection = false } = {}) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 12000);
  const headers = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (csrf) headers["X-CSRF-Token"] = csrf;
  if (protection) headers["X-CSRF-Protection"] = "1";
  try {
    const response = await fetch(path, {
      method, headers, credentials: "same-origin", cache: "no-store", signal: controller.signal,
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
    if (response.status === 204) return null;
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new ApiError(response.status, data);
    return data;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    throw new ApiError(0, { message: error.name === "AbortError"
      ? "Ответа пока нет. Проверь результат и попробуй ещё раз."
      : "Не удалось связаться с сервером. Проверь соединение и повтори." });
  } finally {
    clearTimeout(timeout);
  }
}
