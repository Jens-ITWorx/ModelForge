export function sampleRequest(capability: string): string {
  const samples: Record<string, unknown> = {
    "assistant.ops@1": { messages: [{ role: "user", content: "Geef veilig advies over deze operationele status." }], max_output_tokens: 256, temperature: 0 },
    "rag.embedding@1": { input: ["ModelForge integration check"] },
    "rag.reranking@1": { query: "local AI", documents: [{ id: "one", text: "Local AI infrastructure" }] },
    "document.ocr@1": { content_base64: "REPLACE_WITH_IMAGE_BASE64", media_type: "image/png", language_hint: "auto" },
    "vision.embedding@1": { items: [{ image_base64: "REPLACE_WITH_IMAGE_BASE64", media_type: "image/png" }] },
    "speech.transcription@1": { audio_base64: "REPLACE_WITH_WAV_BASE64", media_type: "audio/wav", language: "auto" },
  };
  return JSON.stringify(samples[capability] ?? {}, null, 2);
}

/** Only server-validated logical capability keys enter code. Never accept live credentials. */
export function projectSnippets(capability: string): Record<string, string> {
  if (!/^[a-z][a-z0-9_.]*@[1-9][0-9]*$/.test(capability)) return {};
  return {
    Environment: `# Replace YOUR_MODELFORGE_ORIGIN with the bare ModelForge origin.\nMODELFORGE_URL=YOUR_MODELFORGE_ORIGIN\nMODELFORGE_TOKEN_FILE=/run/secrets/modelforge-token\nMODELFORGE_CAPABILITY=${capability}`,
    curl: `# Save the capability request in request.json.\n# Pass the header over stdin; keep the key out of command arguments.\nprintf 'Authorization: Bearer %s\\n' "$(cat "$MODELFORGE_TOKEN_FILE")" | \\\n  curl --fail-with-body --max-time 60 --header @- \\\n  --header 'Content-Type: application/json' --data-binary @request.json \\\n  "$MODELFORGE_URL/api/v1/capabilities/$MODELFORGE_CAPABILITY/invoke"`,
    Python: `import json\nfrom pathlib import Path\nfrom modelforge_client import ModelForgeClient\n\nclient = ModelForgeClient.from_env(timeout=60)\nprint(client.health())\nresult = client.invoke(json.loads(Path("request.json").read_text()))\nprint(result)`,
    TypeScript: `import { readFile } from "node:fs/promises";\nimport { ModelForgeClient } from "./modelforge-client.mjs";\n\nconst client = await ModelForgeClient.fromEnv({ timeoutMs: 60000 });\nconsole.log(await client.health());\nconst input = JSON.parse(await readFile("request.json", "utf8"));\nconsole.log(await client.invoke(input));`,
  };
}
