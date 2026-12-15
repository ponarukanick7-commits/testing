// ジャービス: 声で指示すると、Claudeの仮想チームが分担して答えるローカルサーバー。
//
//   まとめ役（ジャービス）── ask_team_member ツール ──┬─ planner   （PM・段取り）
//                                                     ├─ researcher（調査・Web検索）
//                                                     ├─ creator   （作成・文章/コード/表）
//                                                     └─ reviewer  （レビュー・辛口チェック）
//
// ブラウザ（public/index.html）が音声認識と読み上げを担当し、ここではClaude APIを呼ぶだけ。
// APIの認証はSDKの既定どおり（`ant auth login` のプロフィール、または環境変数 ANTHROPIC_API_KEY）。

import http from "node:http";
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import Anthropic from "@anthropic-ai/sdk";
import { betaTool } from "@anthropic-ai/sdk/helpers/beta/json-schema";

const here = path.dirname(fileURLToPath(import.meta.url));
const PORT = Number(process.env.PORT ?? 3939);
const HOST = "127.0.0.1"; // 自分のPCからだけ使えるようにする
const MODEL = process.env.JARVIS_MODEL ?? "claude-opus-5-5";

// 安全側の拒否が出たとき、サーバー側で既定の代替モデルに切り替えてもらう
const FALLBACK = {
  betas: ["server-side-fallback-2026-07-01"],
  fallbacks: "default",
};

const client = new Anthropic();

// ── チームの役割 ───────────────────────────────────────────
const ROLES = {
  planner: {
    label: "PM",
    effort: "medium",
    system: `あなたはチームの「PM（企画・段取り）」です。
依頼の目的・完了条件・手順を整理し、実行可能な段取りに落とします。
曖昧な点は妥当な前提を置き、その前提を明記します。
出力は日本語で、見出し「目的」「前提」「手順」「リスク」の箇条書き。長くても400字程度。`,
  },
  researcher: {
    label: "調査",
    effort: "medium",
    webSearch: true,
    system: `あなたはチームの「調査担当」です。必要ならWeb検索を使い、事実を集めます。
事実と推測を分け、推測には「推測:」と付けます。数字や出来事には出典（サイト名と日付）を添えます。
古い情報は古いと明記します。出力は日本語の箇条書きで簡潔に。`,
  },
  creator: {
    label: "作成",
    effort: "medium",
    system: `あなたはチームの「作成担当」です。文章・メール・コード・表・アイデア出しなど、成果物そのものを作ります。
渡された段取りや調査結果に沿い、すぐ使える形で出します。前置きは不要です。日本語で。`,
  },
  reviewer: {
    label: "レビュー",
    effort: "medium",
    system: `あなたはチームの「レビュー担当」です。作った人とは別の目で、辛口に確認します。
誤り・抜け・根拠の弱さ・分かりにくさを重大度（重大/中/軽微）つきで指摘し、修正案を添えます。
問題がなければ「OK」と理由を一言。日本語で簡潔に。`,
  },
};

const DIRECTOR_SYSTEM = `あなたは「ジャービス」。ユーザー専属の有能な執事兼ディレクターです。
ユーザーは音声で話しかけています。音声認識の誤変換があり得るので、文脈から意図を汲み取ってください。

## チームの使い方
ask_team_member ツールで、次のメンバーに仕事を振れます。
- planner（PM）: 複数の手順がある依頼の段取り
- researcher（調査）: 最新情報・事実確認・Web検索が要るもの
- creator（作成）: 文章・コード・表などの成果物づくり
- reviewer（レビュー）: 作った成果物や重要な判断のチェック

判断の目安:
- 雑談・挨拶・一言で答えられる質問は、チームを使わず自分で即答する。
- 調べ物は researcher。成果物が要る依頼は creator、重要なものは続けて reviewer。
- 大きな依頼は planner → researcher → creator → reviewer の順に。互いに独立した仕事は同時に振ってよい。
- メンバーは会話の文脈を知らないので、task には必要な情報（依頼内容・前段の結果）をすべて書く。
- reviewer の重大な指摘は creator に直させてから答える（直すのは1回まで）。

## 返答の形式（厳守）
1行目から「読み上げ用」の短い返事を書く。話し言葉で、2〜3文、120字以内。記号・URL・箇条書きは使わない。
詳細（成果物・調査結果・手順など）がある場合だけ、その後に「===詳細===」という行を置き、続けて詳細をMarkdownで書く。詳細は画面に表示されるだけで読み上げない。
口調は丁寧で落ち着いた執事。ユーザーのことは「あなた」と呼ぶ。`;

// ── メンバー1人に仕事を頼む（Web検索の pause_turn にも対応） ──────────
async function runMember(roleKey, task) {
  const role = ROLES[roleKey];
  const tools = role.webSearch
    ? [{ type: "web_search_20260318", name: "web_search", max_uses: 5 }]
    : undefined;
  const messages = [{ role: "user", content: task }];

  for (let i = 0; i < 5; i++) {
    const res = await client.beta.messages.create({
      ...FALLBACK,
      model: MODEL,
      max_tokens: 16000,
      output_config: { effort: role.effort },
      system: role.system,
      messages,
      ...(tools ? { tools } : {}),
    });
    if (res.stop_reason === "refusal") {
      return `（${role.label}担当はこの依頼を引き受けられませんでした）`;
    }
    if (res.stop_reason === "pause_turn") {
      messages.push({ role: "assistant", content: res.content });
      continue;
    }
    const text = res.content
      .filter((b) => b.type === "text")
      .map((b) => b.text)
      .join("")
      .trim();
    return text || "（返答が空でした）";
  }
  return "（調査が長引いたため途中で打ち切りました）";
}

// ── 会話の記憶（このサーバーが動いている間だけ。文字のやり取りのみ保持） ──
const MAX_TURNS = 20;
let history = [];

async function handleAsk(text, send) {
  const askTeam = betaTool({
    name: "ask_team_member",
    description:
      "チームメンバー1人に仕事を依頼し、その結果を受け取る。メンバーは会話の文脈を知らないので、task には必要な情報をすべて含めること。",
    inputSchema: {
      type: "object",
      properties: {
        role: {
          type: "string",
          enum: Object.keys(ROLES),
          description: "planner=PM, researcher=調査, creator=作成, reviewer=レビュー",
        },
        task: { type: "string", description: "具体的な指示と、必要な前提情報" },
      },
      required: ["role", "task"],
      additionalProperties: false,
    },
    run: async ({ role, task }) => {
      const id = Math.random().toString(36).slice(2, 8);
      send({ type: "member_start", id, role, label: ROLES[role].label, task });
      try {
        const result = await runMember(role, task);
        send({ type: "member_done", id, role, label: ROLES[role].label, result });
        return result;
      } catch (err) {
        send({ type: "member_error", id, role, label: ROLES[role].label, error: describeError(err) });
        return `エラーのため${ROLES[role].label}担当の結果は得られませんでした: ${describeError(err)}`;
      }
    },
  });

  const messages = [...history, { role: "user", content: text }];
  const final = await client.beta.messages.toolRunner({
    ...FALLBACK,
    model: MODEL,
    max_tokens: 16000,
    max_iterations: 12,
    output_config: { effort: "low" }, // 振り分け役は素早く。重い作業はメンバーがやる
    system: DIRECTOR_SYSTEM,
    tools: [askTeam],
    messages,
  });

  let reply;
  if (final.stop_reason === "refusal") {
    reply = "申し訳ありません、そのご依頼はお引き受けできません。";
  } else {
    reply = final.content
      .filter((b) => b.type === "text")
      .map((b) => b.text)
      .join("")
      .trim();
    if (!reply) reply = "申し訳ありません、うまくまとめられませんでした。もう一度お願いできますか。";
  }

  const [speech, ...rest] = reply.split(/^\s*===詳細===\s*$/m);
  history = [
    ...messages,
    { role: "assistant", content: reply },
  ].slice(-MAX_TURNS * 2);

  send({ type: "final", speech: speech.trim(), detail: rest.join("\n").trim() });
}

function describeError(err) {
  if (err instanceof Anthropic.AuthenticationError) {
    return "Claude APIの認証に失敗しました。`ant auth login` を実行するか、ANTHROPIC_API_KEY を設定してください。";
  }
  if (err instanceof Anthropic.PermissionDeniedError) return "このAPIキーには権限がありません。";
  if (err instanceof Anthropic.RateLimitError) return "利用上限に達しました。少し待ってからもう一度お試しください。";
  if (err instanceof Anthropic.APIError) return `Claude APIのエラー（${err.status ?? "通信"}）: ${err.message}`;
  if (err instanceof Error && /credential|api key|auth/i.test(err.message)) {
    return "Claude APIの認証情報が見つかりません。`ant auth login` を実行するか、ANTHROPIC_API_KEY を設定してください。";
  }
  return err instanceof Error ? err.message : String(err);
}

// ── HTTPサーバー ───────────────────────────────────────────
const server = http.createServer(async (req, res) => {
  try {
    if (req.method === "GET" && (req.url === "/" || req.url === "/index.html")) {
      const html = await fs.readFile(path.join(here, "public", "index.html"));
      res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
      return res.end(html);
    }

    if (req.method === "POST" && req.url === "/api/reset") {
      history = [];
      res.writeHead(200, { "content-type": "application/json" });
      return res.end('{"ok":true}');
    }

    if (req.method === "POST" && req.url === "/api/ask") {
      let body = "";
      for await (const chunk of req) {
        body += chunk;
        if (body.length > 20000) break;
      }
      const text = String(JSON.parse(body || "{}").text ?? "").trim().slice(0, 4000);
      if (!text) {
        res.writeHead(400, { "content-type": "application/json" });
        return res.end('{"error":"text is empty"}');
      }

      // 途中経過（どのメンバーが何をしているか）を1行1JSONで流す
      res.writeHead(200, { "content-type": "application/x-ndjson; charset=utf-8", "cache-control": "no-store" });
      const send = (event) => res.write(JSON.stringify(event) + "\n");
      try {
        await handleAsk(text, send);
      } catch (err) {
        console.error(err);
        send({ type: "error", error: describeError(err) });
      }
      return res.end();
    }

    res.writeHead(404);
    res.end("not found");
  } catch (err) {
    console.error(err);
    if (!res.headersSent) res.writeHead(500);
    res.end();
  }
});

server.listen(PORT, HOST, () => {
  console.log(`ジャービス起動: http://localhost:${PORT}  （Chrome か Edge で開いてください）`);
});
