import { postJsonWithRetry } from "../lib/openaiCompatible";
import { SynthesisProvider, SynthesisRequest } from "./SynthesisProvider";

export class OpenAICompatibleSynthesisProvider implements SynthesisProvider {
  private readonly apiBase: string;

  constructor(
    private readonly apiKey: string,
    private readonly model: string,
    apiBase: string,
    allowedOrigin: string,
    // Reasoning models (DeepSeek's v4 family) bill their working against the
    // same completion budget as the answer, and on this codebase's short,
    // validated JSON prompts the working can spend the whole budget before any
    // JSON appears. Every prompt here is a contract the backend validates
    // anyway, so the thinking buys nothing — but the parameter is not part of
    // the OpenAI-compatible surface, so it is only sent when configured.
    private readonly disableThinking = false,
  ) {
    const endpoint = new URL(apiBase);
    const approved = new URL(allowedOrigin);
    if (endpoint.protocol !== "https:" || endpoint.origin !== approved.origin) {
      throw new Error(`SYNTHESIS_API_BASE must use the approved origin ${approved.origin}`);
    }
    this.apiBase = apiBase.replace(/\/$/, "");
  }

  async complete(request: SynthesisRequest): Promise<string> {
    const messages: { role: string; content: string }[] = [];
    if (request.system) messages.push({ role: "system", content: request.system });
    messages.push({ role: "user", content: request.prompt });

    const body: Record<string, unknown> = {
      model: this.model,
      messages,
      temperature: request.temperature ?? 0.2,
      max_tokens: request.maxTokens ?? 2000,
    };
    if (request.json) body.response_format = { type: "json_object" };
    if (this.disableThinking) body.thinking = { type: "disabled" };

    const parsed = (await postJsonWithRetry(
      `${this.apiBase}/chat/completions`,
      this.apiKey,
      body,
      request.task ?? "synthesis",
      request.timeoutMs === undefined ? undefined : AbortSignal.timeout(request.timeoutMs),
    )) as { choices?: { message?: { content?: string } }[] };
    const content = parsed.choices?.[0]?.message?.content;
    if (!content) throw new Error(`${this.model} returned no completion content`);
    return content;
  }
}
