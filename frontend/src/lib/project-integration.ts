export function sampleRequest(capability: string): string {
  const samples: Record<string, unknown> = {
    "assistant.ops@1": { messages: [{ role: "user", content: "Geef veilig advies over deze operationele status." }], max_output_tokens: 256, temperature: 0 },
    "assistant.fast@1": { model: "assistant.fast@1", messages: [{ role: "user", content: "Vat dit in één zin samen." }], max_tokens: 256 },
    "assistant.general@2": { model: "assistant.general@2", messages: [{ role: "user", content: "Vat dit in één zin samen." }], max_tokens: 256 },
    "assistant.creative@1": { model: "assistant.creative@1", messages: [{ role: "user", content: "Schrijf een korte openingszin." }], max_tokens: 256 },
    "assistant.code@1": { model: "assistant.code@1", messages: [{ role: "user", content: "Schrijf een Python-functie die een lijst omkeert." }], max_tokens: 256 },
    "rag.embedding@1": { input: ["ModelForge integration check"] },
    "rag.reranking@1": { query: "local AI", documents: [{ id: "one", text: "Local AI infrastructure" }] },
    "document.ocr@1": { content_base64: "REPLACE_WITH_IMAGE_BASE64", media_type: "image/png", language_hint: "auto" },
    "vision.embedding@1": { items: [{ image_base64: "REPLACE_WITH_IMAGE_BASE64", media_type: "image/png" }] },
    "speech.transcription@1": { audio_base64: "REPLACE_WITH_WAV_BASE64", media_type: "audio/wav", language: "auto" },
  };
  return JSON.stringify(samples[capability] ?? {}, null, 2);
}

/** Chat capabilities are served on the OpenAI route /v1/chat/completions; assistant.ops@1 is not. */
function isChatCapability(capability: string): boolean {
  return capability.startsWith("assistant.") && !capability.startsWith("assistant.ops@");
}

const CHAT_SAMPLE_MESSAGE = "Vat dit in één zin samen.";
// The chat deadline is 180 s (a cold load included); the client waits a little longer.
const CHAT_MAX_SECONDS = 200;

function chatSnippets(capability: string): Record<string, string> {
  const body = JSON.stringify({ model: capability, messages: [{ role: "user", content: CHAT_SAMPLE_MESSAGE }] });
  return {
    Environment: `# Vervang YOUR_MODELFORGE_ORIGIN door de kale ModelForge-origin.\n# OpenAI-clients gebruiken $MODELFORGE_URL/v1 als base URL; het model is de capability.\nMODELFORGE_URL=YOUR_MODELFORGE_ORIGIN\nMODELFORGE_TOKEN_FILE=/run/secrets/modelforge-token\nMODELFORGE_CAPABILITY=${capability}`,
    curl: `# Chat via de OpenAI-route; "model" is de capability, nooit een modelnaam.\n# Geef de header door via stdin; hou de sleutel buiten de opdrachtargumenten.\nprintf 'Authorization: Bearer %s\\n' "$(cat "$MODELFORGE_TOKEN_FILE")" | \\\n  curl --fail-with-body --max-time ${CHAT_MAX_SECONDS} --header @- \\\n  --header 'Content-Type: application/json' \\\n  --data-binary '${body}' \\\n  "$MODELFORGE_URL/v1/chat/completions"`,
    Python: `import os\nfrom pathlib import Path\nfrom openai import OpenAI\n\nclient = OpenAI(\n    base_url=os.environ["MODELFORGE_URL"] + "/v1",\n    api_key=Path(os.environ["MODELFORGE_TOKEN_FILE"]).read_text().strip(),\n    timeout=${CHAT_MAX_SECONDS},\n)\nanswer = client.chat.completions.create(\n    model="${capability}",\n    messages=[{"role": "user", "content": "${CHAT_SAMPLE_MESSAGE}"}],\n)\nprint(answer.choices[0].message.content)`,
    TypeScript: `import { readFile } from "node:fs/promises";\nimport OpenAI from "openai";\n\nconst client = new OpenAI({\n  baseURL: \`\${process.env.MODELFORGE_URL}/v1\`,\n  apiKey: (await readFile(process.env.MODELFORGE_TOKEN_FILE!, "utf8")).trim(),\n  timeout: ${CHAT_MAX_SECONDS * 1000},\n});\nconst answer = await client.chat.completions.create({\n  model: "${capability}",\n  messages: [{ role: "user", content: "${CHAT_SAMPLE_MESSAGE}" }],\n});\nconsole.log(answer.choices[0].message.content);`,
  };
}

/** Only server-validated logical capability keys enter code. Never accept live credentials. */
export function projectSnippets(capability: string): Record<string, string> {
  if (!/^[a-z][a-z0-9_.]*@[1-9][0-9]*$/.test(capability)) return {};
  if (isChatCapability(capability)) return chatSnippets(capability);
  return {
    Environment: `# Vervang YOUR_MODELFORGE_ORIGIN door de kale ModelForge-origin.\nMODELFORGE_URL=YOUR_MODELFORGE_ORIGIN\nMODELFORGE_TOKEN_FILE=/run/secrets/modelforge-token\nMODELFORGE_CAPABILITY=${capability}`,
    curl: `# Bewaar de capability-aanvraag in request.json.\n# Geef de header door via stdin; hou de sleutel buiten de opdrachtargumenten.\nprintf 'Authorization: Bearer %s\\n' "$(cat "$MODELFORGE_TOKEN_FILE")" | \\\n  curl --fail-with-body --max-time 60 --header @- \\\n  --header 'Content-Type: application/json' --data-binary @request.json \\\n  "$MODELFORGE_URL/api/v1/capabilities/$MODELFORGE_CAPABILITY/invoke"`,
    Python: `import json\nfrom pathlib import Path\nfrom modelforge_client import ModelForgeClient\n\nclient = ModelForgeClient.from_env(timeout=60)\nprint(client.health())\nresult = client.invoke(json.loads(Path("request.json").read_text()))\nprint(result)`,
    TypeScript: `import { readFile } from "node:fs/promises";\nimport { ModelForgeClient } from "./modelforge-client.mjs";\n\nconst client = await ModelForgeClient.fromEnv({ timeoutMs: 60000 });\nconsole.log(await client.health());\nconst input = JSON.parse(await readFile("request.json", "utf8"));\nconsole.log(await client.invoke(input));`,
  };
}
