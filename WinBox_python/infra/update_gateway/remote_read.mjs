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
export async function readRemoteObject(send, input, consume, progress = () => {}) {
  for (let attempt = 1; attempt <= 3; attempt++) {
    let remote;
    try {
      remote = await send(new GetObjectCommand(input));
      return await consume(remote);
    } catch (error) {
      if (attempt === 3 || !interrupted(error)) throw error;
      progress("Interrupted object read; retry " + attempt + "/2");
    } finally {
      remote?.Body?.destroy?.();
    }
  }
}
