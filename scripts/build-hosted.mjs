import { cp, readFile, writeFile } from "node:fs/promises";
import { build } from "esbuild";

await cp("static", "public", { recursive: true });
const page = await readFile("static/index.html", "utf8");
await writeFile("public/index.html", page.replace(
  /(<script src="\/app\.js\?v=\d+" defer><\/script>)/,
  '<script src="/hosting.js" defer></script>\n  $1',
));
await build({
  stdin: {
    contents: 'import {upload} from "@vercel/blob/client"; window.fieldTrackHosting = {upload};',
    resolveDir: process.cwd(),
  },
  bundle: true,
  minify: true,
  outfile: "public/hosting.js",
});
