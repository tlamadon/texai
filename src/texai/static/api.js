// Tiny fetch helpers. Errors from the backend arrive as
// {detail: {error, message}}; surface `message` so toasts stay readable, and
// `error` on the thrown Error as `.code`.

async function unwrap(response) {
  if (response.ok) {
    return response.status === 204 ? null : response.json();
  }
  let message = `${response.status} ${response.statusText}`;
  let code = '';
  let detail = null;
  try {
    const body = await response.json();
    detail = body.detail;
    if (typeof detail === 'string') {
      message = detail;
    } else if (detail && typeof detail.message === 'string') {
      message = detail.message;
      code = typeof detail.error === 'string' ? detail.error : '';
    } else if (Array.isArray(detail) && detail.length) {
      // FastAPI validation errors
      message = detail.map((d) => `${(d.loc || []).join('.')}: ${d.msg}`).join('; ');
    }
  } catch {
    /* keep the status line */
  }
  const error = new Error(message);
  error.status = response.status;
  // The machine-readable half of the same answer: callers that can recover
  // from one particular failure should not have to match on its prose.
  error.code = code;
  // And whatever else came with it: the documents to choose between, say.
  error.detail = detail && typeof detail === 'object' && !Array.isArray(detail) ? detail : {};
  throw error;
}

export async function getJSON(url) {
  return unwrap(await fetch(url, { cache: 'no-store' }));
}

export async function postJSON(url, body, { signal } = {}) {
  return unwrap(
    await fetch(url, {
      method: 'POST',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      // Callers that can be superseded (ghost-text completion) pass a signal so
      // a newer request, or a keystroke, can abort the one still in flight.
      signal,
    })
  );
}

// The other verbs, for what is renamed or removed and not made.
export async function sendJSON(method, url, body) {
  return unwrap(
    await fetch(url, {
      method,
      cache: 'no-store',
      headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  );
}
