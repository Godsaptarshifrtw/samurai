import { createHmac, timingSafeEqual } from "node:crypto";
import { handleUpload } from "@vercel/blob/client";

export default async function handler(request, response) {
  if (request.method !== "POST") return response.status(405).json({error: "Use POST."});
  try {
    const result = await handleUpload({
      body: request.body,
      request,
      token: process.env.BLOB_READ_WRITE_TOKEN,
      onBeforeGenerateToken(pathname) {
        const value = /(?:^|;\s*)fieldtrack_session=([^;]+)/.exec(request.headers.cookie || "")?.[1];
        const parsed = /^([a-f0-9]{32})\.(\d+)\.([a-f0-9]{64})$/.exec(value || "");
        if (!parsed || !process.env.FIELDTRACK_SESSION_SECRET) throw new Error("Sign in first.");
        const [, id, expires, signature] = parsed;
        const expected = createHmac("sha256", process.env.FIELDTRACK_SESSION_SECRET)
          .update(`${id}.${expires}`).digest();
        if (Number(expires) < Date.now() / 1000 || !timingSafeEqual(expected, Buffer.from(signature, "hex"))) {
          throw new Error("Your session expired. Sign in again.");
        }
        if (!new RegExp(`^uploads/${id}/[a-f0-9]{32}\\.mp4$`).test(pathname)) {
          throw new Error("Invalid upload path.");
        }
        return { allowedContentTypes: ["video/mp4", "application/octet-stream"],
          maximumSizeInBytes: 100 * 1024 * 1024, validUntil: Date.now() + 10 * 60 * 1000 };
      },
      onUploadCompleted() {},
    });
    return response.status(200).json(result);
  } catch {
    return response.status(400).json({error: "Could not authorize the private upload. Check your session and Blob setup."});
  }
}
