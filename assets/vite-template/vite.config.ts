import { spawn } from "node:child_process";
import { existsSync, readFileSync, readdirSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

const MEDIA_DIR = path.resolve(__dirname, "public/media");
const LESSON_LINK_DIR = path.resolve(__dirname, "public/data/lessons");
const REGISTRY_LINK = path.resolve(__dirname, "public/data/registry.json");
const SLUG = /^[a-z0-9][a-z0-9_-]*$/;

function realpathOrNull(file: string): string | null {
  try {
    return realpathSync(file);
  } catch {
    return null;
  }
}

function readRawKey(lessonPath: string): string | undefined {
  try {
    const raw = JSON.parse(readFileSync(lessonPath, "utf-8")).raw;
    return typeof raw === "string" && SLUG.test(raw) ? raw : undefined;
  } catch {
    return undefined;
  }
}

// DELETE /api/lesson?id=<id> removes a Library item: its materials folder, its raw folder (meeting recordings,
// when no other lesson uses it), its links under public/, and its registry entry. Dev server only, like /api/clip.
// The working folder is found through the public/data links, so it works wherever the materials live.
function lessonDelete(): Plugin {
  return {
    name: "lesson-delete",
    configureServer(server) {
      server.middlewares.use("/api/lesson", (req, res) => {
        const id = new URL(req.url ?? "", "http://localhost").searchParams.get("id") ?? "";
        const lessonLink = path.join(LESSON_LINK_DIR, `${id}.json`);
        const lessonPath = SLUG.test(id) ? realpathOrNull(lessonLink) : null;
        const registryPath = realpathOrNull(REGISTRY_LINK);
        const workingDir = registryPath ? path.dirname(registryPath) : null;
        const materialsDir = workingDir ? path.join(workingDir, "materials") : null;
        const folder = lessonPath ? path.dirname(lessonPath) : null;
        // Only delete folders that sit directly in the working folder's materials/.
        if (req.method !== "DELETE" || !folder || !materialsDir || path.dirname(folder) !== materialsDir) {
          res.statusCode = 400;
          res.end("Bad delete request");
          return;
        }

        const rawKey = readRawKey(lessonPath!);
        const mediaLinks = readdirSync(MEDIA_DIR).filter((name) => {
          const target = realpathOrNull(path.join(MEDIA_DIR, name));
          return target !== null && target.startsWith(folder + path.sep);
        });
        rmSync(folder, { recursive: true, force: true });

        const rawStillUsed = readdirSync(materialsDir).some(
          (other) => readRawKey(path.join(materialsDir, other, "lesson.json")) === rawKey,
        );
        if (rawKey && !rawStillUsed) rmSync(path.join(workingDir!, "raw", rawKey), { recursive: true, force: true });

        rmSync(lessonLink, { force: true });
        for (const name of mediaLinks) rmSync(path.join(MEDIA_DIR, name), { force: true });

        const registry = JSON.parse(readFileSync(registryPath!, "utf-8"));
        registry.lessons = (registry.lessons ?? []).filter((entry: { id?: string }) => entry.id !== id);
        writeFileSync(registryPath!, JSON.stringify(registry, null, 2) + "\n", "utf-8");

        res.statusCode = 204;
        res.end();
      });
    },
  };
}

// GET /api/clip?media=/media/x.m4a&start=12.3&end=18.9 returns that part of the media as an MP3.
// Only the dev server has this, which is fine for a local study tool.
function clipDownload(): Plugin {
  return {
    name: "clip-download",
    configureServer(server) {
      server.middlewares.use("/api/clip", (req, res) => {
        const params = new URL(req.url ?? "", "http://localhost").searchParams;
        const media = path.resolve(MEDIA_DIR, path.basename(params.get("media") ?? ""));
        const start = Number(params.get("start"));
        const end = Number(params.get("end"));
        if (!media.startsWith(MEDIA_DIR + path.sep) || !existsSync(media) || !(start >= 0) || !(end > start)) {
          res.statusCode = 400;
          res.end("Bad clip request");
          return;
        }

        const name = (params.get("name") ?? "clip").replace(/[^\w.-]+/g, "-");
        res.setHeader("Content-Type", "audio/mpeg");
        res.setHeader("Content-Disposition", `attachment; filename="${name}.mp3"`);
        const ffmpeg = spawn("ffmpeg", [
          "-v", "error", "-ss", String(start), "-i", media, "-t", String(end - start),
          "-vn", "-c:a", "libmp3lame", "-q:a", "4", "-f", "mp3", "pipe:1",
        ]);
        ffmpeg.stdout.pipe(res);
        ffmpeg.on("error", () => res.destroy());
        req.on("close", () => ffmpeg.kill());
      });
    },
  };
}

export default defineConfig({
  plugins: [react(), clipDownload(), lessonDelete()],
});
