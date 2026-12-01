export interface Message { role: 'system' | 'user' | 'assistant'; content: string }
export interface Tool {
  name: string;
  description: string;
  parameters: object;
  imageFiles?(result: unknown): string[];
  execute(args: Record<string, string | number>): unknown;
}
export function runCompanion(options: {
  apiKey: string; baseURL: string; model: string; messages: Message[]; tools: Tool[];
  needsEvidence?:()=>{tools:string[];instruction:string}|undefined;
  workspace?: string; onTool?: (name: string) => void;
  onText: (text: string) => void; signal: AbortSignal;
}): Promise<string>;
