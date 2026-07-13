import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";

type Citation = { evidence_id: string; quote: string };
type Source = {
  source_id: string;
  title: string;
  url: string;
  evidence_ids: string[];
  citations: Citation[];
};
type Run = {
  run_id: string;
  status: string;
  answer?: string;
  warnings: string[];
  sources: Source[];
};
type HistoryItem = Pick<Run, "run_id" | "status"> & { question: string };
type RuntimeSettings = {
  search_provider: string;
  ollama_chat_model: string;
  ollama_embedding_model: string;
  enable_embeddings: boolean;
  enable_playwright: boolean;
};

const api = import.meta.env.VITE_API_BASE ?? "http://127.0.0.1:8000";
const terminalStatuses = new Set(["completed", "failed", "cancelled"]);

function loadHistory(): HistoryItem[] {
  try {
    return JSON.parse(localStorage.getItem("groundedseek-history") ?? "[]") as HistoryItem[];
  } catch {
    return [];
  }
}

function Answer({ answer, sources }: { answer: string; sources: Source[] }) {
  return <article>{answer.split(/(\[S\d+\])/).map((part, index) => {
    const citation = /^\[S(\d+)\]$/.exec(part);
    if (!citation) return part;
    const source = sources[Number(citation[1]) - 1];
    return <span className="citation" key={`${part}-${index}`} title={source?.citations[0]?.quote ?? "未找到对应证据"}>{part}</span>;
  })}</article>;
}

function App() {
  const [question, setQuestion] = useState("");
  const [scope, setScope] = useState<"web" | "domains">("web");
  const [domains, setDomains] = useState("");
  const [run, setRun] = useState<Run>();
  const [error, setError] = useState("");
  const [steps, setSteps] = useState<string[]>([]);
  const [history, setHistory] = useState<HistoryItem[]>(loadHistory);
  const [settings, setSettings] = useState<RuntimeSettings>();

  useEffect(() => {
    fetch(`${api}/api/v1/settings`)
      .then((response) => response.ok ? response.json() : Promise.reject())
      .then(setSettings)
      .catch(() => setError("无法读取运行配置，请确认后端服务已启动。"));
  }, []);

  const remember = (next: Run, askedQuestion: string) => {
    const item = { run_id: next.run_id, status: next.status, question: askedQuestion };
    setHistory((items) => {
      const updated = [item, ...items.filter((existing) => existing.run_id !== item.run_id)].slice(0, 10);
      localStorage.setItem("groundedseek-history", JSON.stringify(updated));
      return updated;
    });
  };

  const readRun = async (runId: string, askedQuestion: string) => {
    const response = await fetch(`${api}/api/v1/runs/${runId}`);
    if (!response.ok) throw new Error("无法读取研究任务状态。");
    const next = await response.json() as Run;
    setRun(next);
    remember(next, askedQuestion);
    return next;
  };

  const submit = async () => {
    setError("");
    setSteps([]);
    try {
      const allowed_domains = scope === "domains"
        ? domains.split(/[,\s]+/).map((domain) => domain.trim()).filter(Boolean)
        : [];
      if (scope === "domains" && allowed_domains.length === 0) {
        setError("请至少输入一个允许搜索的域名。");
        return;
      }
      const response = await fetch(`${api}/api/v1/runs`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, use_web: true, allowed_domains }),
      });
      if (!response.ok) throw new Error("无法创建研究任务。");
      const created = await response.json() as Pick<Run, "run_id" | "status">;
      setRun({ ...created, warnings: [], sources: [] });
      remember({ ...created, warnings: [], sources: [] }, question);

      const events = new EventSource(`${api}/api/v1/runs/${created.run_id}/events`);
      events.addEventListener("run.step", (event) => {
        const node = JSON.parse(event.data).node as string;
        setSteps((items) => [...items, node]);
      });
      ["run.completed", "run.failed", "run.cancelled"].forEach((name) => {
        events.addEventListener(name, () => events.close());
      });

      const poll = async () => {
        try {
          const next = await readRun(created.run_id, question);
          if (!terminalStatuses.has(next.status)) window.setTimeout(poll, 800);
        } catch (pollError) {
          events.close();
          setError(pollError instanceof Error ? pollError.message : "研究任务读取失败。");
        }
      };
      void poll();
    } catch (submitError) {
      setError(submitError instanceof Error ? submitError.message : "研究任务创建失败。");
    }
  };

  const cancel = async () => {
    if (!run) return;
    const response = await fetch(`${api}/api/v1/runs/${run.run_id}/cancel`, { method: "POST" });
    if (!response.ok) return setError("任务当前无法取消。");
    setRun(await response.json() as Run);
  };

  const openHistory = async (item: HistoryItem) => {
    setError("");
    setQuestion(item.question);
    try {
      await readRun(item.run_id, item.question);
    } catch (historyError) {
      setError(historyError instanceof Error ? historyError.message : "无法读取历史任务。");
    }
  };

  return <main>
    <header><h1>GroundedSeek</h1><p>本地优先、可追溯的联网研究。</p></header>
    <section className="composer" aria-label="新建研究">
      <label htmlFor="question">研究问题</label>
      <textarea id="question" value={question} onChange={(event) => setQuestion(event.target.value)} placeholder="输入需要核查的研究问题" />
      <div className="controls">
        <label><input type="radio" checked={scope === "web"} onChange={() => setScope("web")} /> 全网搜索</label>
        <label><input type="radio" checked={scope === "domains"} onChange={() => setScope("domains")} /> 指定域名</label>
        {scope === "domains" && <input aria-label="允许搜索的域名" value={domains} onChange={(event) => setDomains(event.target.value)} placeholder="example.com, docs.example.org" />}
        <button disabled={!question.trim()} onClick={() => void submit()}>开始研究</button>
        {run && !terminalStatuses.has(run.status) && <button className="secondary" onClick={() => void cancel()}>取消任务</button>}
      </div>
    </section>
    {error && <p className="error" role="alert">{error}</p>}
    {run && <section className="result"><h2>状态：{run.status}</h2>
      {steps.length > 0 && <ol className="timeline">{steps.map((step, index) => <li key={`${step}-${index}`}>{step}</li>)}</ol>}
      {run.answer && <Answer answer={run.answer} sources={run.sources} />}
      {run.warnings.map((warning) => <p className="warning" key={warning}>{warning}</p>)}
      {run.sources.length > 0 && <div><h3>来源与引用</h3>{run.sources.map((source, index) => <details className="source" key={source.source_id}>
        <summary><span>S{index + 1}</span> {source.title}</summary>
        <a href={source.url} target="_blank" rel="noreferrer">打开原文</a>
        {source.citations.map((citation) => <blockquote key={citation.evidence_id}>{citation.quote}</blockquote>)}
      </details>)}</div>}
    </section>}
    <section className="panel"><h2>历史记录</h2>{history.length === 0 ? <p>尚无本地历史记录。</p> : <ul>{history.map((item) => <li key={item.run_id}><button className="history" onClick={() => void openHistory(item)}>{item.question}</button><small>{item.status}</small></li>)}</ul>}</section>
    <section className="panel"><h2>运行设置</h2>{settings ? <dl><dt>搜索 Provider</dt><dd>{settings.search_provider}</dd><dt>本地模型</dt><dd>{settings.ollama_chat_model}</dd><dt>Embedding</dt><dd>{settings.enable_embeddings ? settings.ollama_embedding_model : "未启用"}</dd><dt>动态网页回退</dt><dd>{settings.enable_playwright ? "已启用" : "未启用"}</dd></dl> : <p>正在读取运行设置…</p>}</section>
  </main>;
}

createRoot(document.getElementById("root")!).render(<App />);
