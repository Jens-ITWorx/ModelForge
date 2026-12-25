import { describe, expect, it } from "vitest";
import { projectSnippets, sampleRequest } from "./project-integration";

const CHAT = ["assistant.fast@1", "assistant.general@2", "assistant.creative@1", "assistant.code@1"];

describe("project integration snippets", () => {
  it.each(CHAT)("sends %s through the OpenAI chat route, not the capability invoke route", (capability) => {
    const snippets = projectSnippets(capability);
    expect(snippets.curl).toContain("$MODELFORGE_URL/v1/chat/completions");
    expect(snippets.curl).not.toContain("/invoke");
    expect(snippets.curl).toContain(`"model":"${capability}"`);
    expect(snippets.curl).toContain('"role":"user"');
    expect(snippets.curl).toContain("Vat dit in één zin samen.");
    for (const snippet of Object.values(snippets)) expect(snippet).not.toContain("/invoke");
  });

  it("gives a chat call time for the 180 s chat deadline", () => {
    const snippets = projectSnippets("assistant.general@2");
    const maxTime = Number(/--max-time (\d+)/.exec(snippets.curl)?.[1]);
    expect(maxTime).toBeGreaterThan(180);
    expect(snippets.Python).toContain('base_url=os.environ["MODELFORGE_URL"] + "/v1"');
    expect(snippets.Python).toContain('model="assistant.general@2"');
    expect(snippets.TypeScript).toContain("`${process.env.MODELFORGE_URL}/v1`");
    expect(snippets.TypeScript).toContain('model: "assistant.general@2"');
  });

  it("keeps the key out of the command line for chat as well", () => {
    const curl = projectSnippets("assistant.code@1").curl;
    expect(curl).toContain("--header @-");
    expect(curl).toContain("MODELFORGE_TOKEN_FILE");
  });

  it("keeps the capability invoke route for other capabilities and assistant.ops@1", () => {
    expect(projectSnippets("rag.embedding@1").curl).toContain("/api/v1/capabilities/$MODELFORGE_CAPABILITY/invoke");
    expect(projectSnippets("assistant.ops@1").curl).toContain("/api/v1/capabilities/$MODELFORGE_CAPABILITY/invoke");
    expect(projectSnippets("rag.embedding@1").curl).toContain("--max-time 60");
  });

  it("names the capability, never a model, in the chat sample request", () => {
    expect(JSON.parse(sampleRequest("assistant.general@2")).model).toBe("assistant.general@2");
  });
});
