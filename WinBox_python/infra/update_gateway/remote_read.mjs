import {GetObjectCommand} from "@aws-sdk/client-s3";

const NETWORK_CODES = new Set(["ECONNRESET", "ETIMEDOUT", "EPIPE", "ECONNABORTED", "UND_ERR_SOCKET", "UND_ERR_CONNECT_TIMEOUT", "UND_ERR_BODY_TIMEOUT"]);
function interrupted(error) {
  for (let current = error, depth = 0; current && depth < 8; current = current.cause, depth++) {
    if (NETWORK_CODES.has(current.code) || ["TimeoutError", "AbortError", "RequestTimeout"].includes(current.name)) return true;
    if (current.message === "aborted" && current.code === "ECONNRESET") return true;
  }
  return false;
}

// Retry only interrupted transport reads; each attempt owns its stream and proof state.
export async function readRemoteObject(send, input, consume, progress = () => {}, timeoutMs = 180000) {
  if (!Number.isSafeInteger(timeoutMs) || timeoutMs < 1) throw new Error("Invalid read deadline");
  for (let attempt = 1; attempt <= 3; attempt++) {
    let remote, timer;
    const controller = new AbortController();
    const deadline = new Promise((_, reject) => {
      timer = setTimeout(() => {
        const error = Object.assign(new Error("Object read deadline exceeded"), {name: "TimeoutError"});
        controller.abort(error);reject(error);
      }, timeoutMs);
    });
    try {
      const operation = (async () => {
        remote = await send(new GetObjectCommand(input), {abortSignal: controller.signal});
        controller.signal.throwIfAborted();
        return consume(remote);
      })();
      return await Promise.race([operation, deadline]);
    } catch (error) {
      if (attempt === 3 || !interrupted(error)) throw error;
      progress("Interrupted object read; retry " + attempt + "/2");
    } finally {
      clearTimeout(timer);
      remote?.Body?.destroy?.();
    }
  }
}
