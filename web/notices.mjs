import { readFile, writeFile } from "node:fs/promises";

const packages = ["react", "react-dom", "scheduler", "zod", "@fontsource-variable/manrope"];
const notices = await Promise.all(packages.map(async (name) => {
  const [metadata, text] = await Promise.all([
    readFile(`node_modules/${name}/package.json`, "utf8"),
    readFile(`node_modules/${name}/LICENSE`, "utf8"),
  ]);
  return `${name} ${JSON.parse(metadata).version}\n\n${text.trim()}`;
}));
await writeFile("dist/THIRD_PARTY_NOTICES.txt", notices.join("\n\n----------------\n\n") + "\n");
