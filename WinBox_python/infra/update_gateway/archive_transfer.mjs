import fs from "node:fs/promises";
import crypto from "node:crypto";
import {
  CreateMultipartUploadCommand, UploadPartCommand, CompleteMultipartUploadCommand,
  AbortMultipartUploadCommand, HeadObjectCommand, GetObjectCommand
} from "@aws-sdk/client-s3";

import {readRemoteObject} from "./remote_read.mjs";

export const PART_BYTES = 5 * 1024 * 1024;

// 持有发布锁并通过容量校验后，最多并发三个分块；失败回收本次上传。
export async function uploadArchive(send, bucket, job, progress = () => {}) {
  const file = await fs.open(job.archive, "r");
  let uploadId;
  try {
    if ((await file.stat()).size !== job.size) throw new Error("Archive size changed");
    const started = await send(new CreateMultipartUploadCommand({
      Bucket: bucket, Key: job.key, ContentType: "application/zip", Metadata: {sha256: job.sha256}
    }));
    uploadId = started.UploadId;
    if (!uploadId) throw new Error("Multipart upload ID missing");
    const parts = [], count = Math.ceil(job.size / PART_BYTES);
    for (let first = 0; first < count; first += 3) {
      const results = await Promise.allSettled(
        Array.from({length: Math.min(3, count - first)}, async (_, index) => {
          const part = first + index, offset = part * PART_BYTES;
          const length = Math.min(PART_BYTES, job.size - offset);
          const body = Buffer.alloc(length);
          let done = 0;
          while (done < length) {
            const result = await file.read(body, done, length - done, offset + done);
            if (!result.bytesRead) throw new Error("Archive shortened during upload");
            done += result.bytesRead;
          }
          const result = await send(new UploadPartCommand({
            Bucket: bucket, Key: job.key, UploadId: uploadId, PartNumber: part + 1,
            Body: body, ContentLength: length,
            ContentMD5: crypto.createHash("md5").update(body).digest("base64")
          }));
          if (!result.ETag) throw new Error("Upload part ETag missing");
          return {PartNumber: part + 1, ETag: result.ETag};
        })
      );
      const failed = results.find(result => result.status === "rejected");
      if (failed) throw failed.reason;
      parts.push(...results.map(result => result.value));
      progress("Archive parts uploaded: " + parts.length + "/" + count);
    }
    // All cooperating writers share the lease; never overwrite a committed object.
    try {
      await send(new HeadObjectCommand({Bucket: bucket, Key: job.key}));
      throw new Error("Archive appeared during upload; refusing to overwrite");
    } catch (error) {
      if (!["NotFound", "NoSuchKey"].includes(error.name)) throw error;
    }
    await send(new CompleteMultipartUploadCommand({
      Bucket: bucket, Key: job.key, UploadId: uploadId, MultipartUpload: {Parts: parts}
    }));
    uploadId = undefined;
  } catch (error) {
    if (uploadId) {
      try {
        await send(new AbortMultipartUploadCommand({Bucket: bucket, Key: job.key, UploadId: uploadId}));
      } catch (cleanupError) {
        throw new AggregateError([error, cleanupError], "Archive upload failed and multipart cleanup failed");
      }
    }
    throw error;
  } finally {
    await file.close();
  }
}

// 逐段回读并计算全文件指纹，拒绝错误范围、截断或内容损坏。
export const VERIFY_BYTES = 1024 * 1024;
export async function verifyArchive(send, bucket, job, progress = () => {}) {
  const hash = crypto.createHash("sha256");
  let bytes = 0;
  const count = Math.ceil(job.size / VERIFY_BYTES);
  for (let first = 0; first < count; first += 3) {
    const results = await Promise.allSettled(
      Array.from({length: Math.min(3, count - first)}, async (_, index) => {
        const start = (first + index) * VERIFY_BYTES;
        const end = Math.min(job.size - 1, start + VERIFY_BYTES - 1);
        const expected = end - start + 1;
        return readRemoteObject(send, {
          Bucket: bucket, Key: job.key, Range: "bytes=" + start + "-" + end
        }, async remote => {
          if (remote.ContentRange !== "bytes " + start + "-" + end + "/" + job.size ||
              remote.ContentLength !== expected) throw new Error("Remote archive range mismatch");
          const buffer = Buffer.alloc(expected);
          let received = 0;
          for await (const chunk of remote.Body) {
            if (received + chunk.length > expected) throw new Error("Remote archive range exceeded");
            chunk.copy(buffer, received);received += chunk.length;
          }
          if (received !== expected) throw new Error("Remote archive range truncated");
          return buffer;
        }, progress);
      })
    );
    const failed = results.find(result => result.status === "rejected");
    if (failed) throw failed.reason;
    for (const result of results) {hash.update(result.value);bytes += result.value.length;}
    progress("Archive bytes verified: " + bytes + "/" + job.size);
  }
  if (bytes !== job.size || hash.digest("hex") !== job.sha256)
    throw new Error("Remote package SHA256 mismatch; active manifest unchanged");
}
