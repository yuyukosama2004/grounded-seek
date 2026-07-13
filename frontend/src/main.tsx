import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";

type Citation = { label: string; source_id: string; evidence_ids: string[] };
type Evidence = { evidence_id: string; source_id: string; quote: string };
type Source = { source_id: string; title: string; url: string; citation_label: string };
type Artifact = {
  run_id: string;
  project_id?: string | null;
  question: string;
  status: string;
  answer?: string | null;
  citations: Citation[];
  sources: Source[];
  evidence: Evidence[];
  warnings: string[];
  execution_summary: { evidence_count: number; source_count: number; search_rounds: number };
};
type Run = { run_id: string; status: string; question?: string; warnings: string[] };
type HistoryItem = { run_id: string; project_id?: string | null; question: string; status: string };
type Project = { project_id: string; title: string; description?: string | null; run_count: number };
type RuntimeSettings = {
  search_provider: string;
  ollama_chat_model: string;
  enable_embeddings: boolean;
  enable_playwright: boolean;
};

const api = import.meta.env.VITE_API_BASE ?? "http://127.0.0.1:8000";
const terminalStatuses = new Set(["completed", "failed", "cancelled"]);

function Answer({ artifact, onEvidence }: { artifact: Artifact; onEvidence: (id: string) => void }) {
  const citations = new Map(artifact.citations.map((citation) => [citation.label, citation]));
  return <article>{(artifact.answer ?? "").split(/(\[S\d+\])/).map((part, index) => {
    const label = /^\[(S\d+)\]$/.exec(part)?.[1];
    const citation = label ? citations.get(label) : undefined;
    if (!citation) return part;
    return <button className="citation" key={`${part}-${index}`} onClick={() => onEvidence(citation.evidence_ids[0])}>{part}</button>;
  })}</article>;
}

function App() {
  const [question, setQuestion] = useState("");
  const [scope, setScope] = useState<"web" | "domains">("web");
  const [domains, setDomains] = useState("");
  const [run, setRun] = useState<Run>();
  const [artifact, setArtifact] = useState<Artifact>();
  const [projects, setProjects] = useState<Project[]>([]);
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [projectId, setProjectId] = useState("");
  const [newProjectTitle, setNewProjectTitle] = useState("");
  const [focusedEvidence, setFocusedEvidence] = useState("");
  const [error, setError] = useState("");
  const [steps, setSteps] = useState<string[]>([]);
  const [settings, setSettings] = useState<RuntimeSettings>();
  const [mcpReady, setMcpReady] = useState(false);

  const refreshWorkspace = async () => {
    const [projectResponse, historyResponse] = await Promise.all([
      fetch(`${api}/api/v1/projects`), fetch(`${api}/api/v1/runs`),
    ]);
    if (!projectResponse.ok || !historyResponse.ok) throw new Error("无法读取研究工作台历史。");
    setProjects(await projectResponse.json() as Project[]);
    setHistory(await historyResponse.json() as HistoryItem[]);
  };

  useEffect(() => {
    void Promise.all([
      fetch(`${api}/api/v1/settings`).then((response) => response.ok ? response.json() : Promise.reject()),
      fetch(`${api}/api/v1/capabilities`).then((response) => response.ok ? response.json() : Promise.reject()),
      refreshWorkspace(),
    ]).then(([runtime]) => {
      setSettings(runtime as RuntimeSettings);
      setMcpReady(true);
    }).catch(() => setError("无法读取后端工作台信息，请确认服务已启动。"));
  }, []);

  const loadArtifact = async (runId: string) => {
    const response = await fetch(`${api}/api/v1/runs/${runId}/result?max_evidence_items=50&max_quote_chars=4000`);
    if (!response.ok) throw new Error("无法读取研究结果。");
    const next = await response.json() as Artifact;
    setArtifact(next);
    return next;
  };

  const readRun = async (runId: string) => {
    const response = await fetch(`${api}/api/v1/runs/${runId}`);
    if (!response.ok) throw new Error("无法读取研究任务状态。");
    const next = await response.json() as Run;
    setRun(next);
    if (terminalStatuses.has(next.status)) await loadArtifact(runId);
    return next;
  };

  const submit = async () => {
    setError(""); setSteps([]); setArtifact(undefined);
    try {
      const allowed_domains = scope === "domains" ? domains.split(/[,\s]+/).filter(Boolean) : [];
      if (scope === "domains" && allowed_domains.length === 0) throw new Error("请至少输入一个允许搜索的域名。");
      const response = await fetch(`${api}/api/v1/runs`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, use_web: true, allowed_domains, project_id: projectId || undefined }),
      });
      if (!response.ok) throw new Error("无法创建研究任务。");
      const created = await response.json() as Run;
      setRun({ ...created, warnings: [] });
      await refreshWorkspace();
      const events = new EventSource(`${api}/api/v1/runs/${created.run_id}/events`);
      events.addEventListener("run.step", (event) => setSteps((items) => [...items, JSON.parse(event.data).node as string]));
      ["run.completed", "run.failed", "run.cancelled"].forEach((name) => events.addEventListener(name, () => events.close()));
      const poll = async () => {
        try {
          const next = await readRun(created.run_id);
          if (!terminalStatuses.has(next.status)) window.setTimeout(poll, 800);
          else await refreshWorkspace();
        } catch (cause) { events.close(); setError(cause instanceof Error ? cause.message : "研究任务读取失败。"); }
      };
      void poll();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "研究任务创建失败。"); }
  };

  const createProject = async () => {
    try {
      const response = await fetch(`${api}/api/v1/projects`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title: newProjectTitle }),
      });
      if (!response.ok) throw new Error("无法创建项目。");
      const created = await response.json() as Project;
      setProjectId(created.project_id); setNewProjectTitle(""); await refreshWorkspace();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "无法创建项目。"); }
  };

  const cancel = async () => {
    if (!run) return;
    const response = await fetch(`${api}/api/v1/runs/${run.run_id}/cancel`, { method: "POST" });
    if (!response.ok) { setError("任务当前无法取消。"); return; }
    await readRun(run.run_id);
  };

  const openHistory = async (item: HistoryItem) => {
    setError(""); setQuestion(item.question); setProjectId(item.project_id ?? "");
    try { await readRun(item.run_id); } catch (cause) { setError(cause instanceof Error ? cause.message : "无法读取历史任务。"); }
  };

  return <main>
    <header><h1>GroundedSeek</h1><p>本地优先、可追溯的联网研究工作台。</p></header>
    <section className="composer" aria-label="新建研究">
      <label htmlFor="question">研究问题</label>
      <textarea id="question" value={question} onChange={(event) => setQuestion(event.target.value)} placeholder="输入需要核查的研究问题" />
      <div className="controls"><label>归属项目<select value={projectId} onChange={(event) => setProjectId(event.target.value)}><option value="">未归档</option>{projects.map((project) => <option key={project.project_id} value={project.project_id}>{project.title}</option>)}</select></label>
        <label><input type="radio" checked={scope === "web"} onChange={() => setScope("web")} /> 全网搜索</label>
        <label><input type="radio" checked={scope === "domains"} onChange={() => setScope("domains")} /> 指定域名</label>
        {scope === "domains" && <input aria-label="允许搜索的域名" value={domains} onChange={(event) => setDomains(event.target.value)} placeholder="example.com" />}
        <button disabled={!question.trim()} onClick={() => void submit()}>开始研究</button>
        {run && !terminalStatuses.has(run.status) && <button className="secondary" onClick={() => void cancel()}>取消任务</button>}</div>
    </section>
    {error && <p className="error" role="alert">{error}</p>}
    {run && <section className="result"><h2>状态：{run.status}</h2>{steps.length > 0 && <ol className="timeline">{steps.map((step, index) => <li key={`${step}-${index}`}>{step}</li>)}</ol>}
      {artifact && <><Answer artifact={artifact} onEvidence={setFocusedEvidence} />{artifact.warnings.map((warning) => <p className="warning" key={warning}>{warning}</p>)}
        <div className="exports"><a href={`${api}/api/v1/runs/${artifact.run_id}/export?format=markdown`}>导出 Markdown</a><a href={`${api}/api/v1/runs/${artifact.run_id}/export?format=json`}>导出 JSON</a></div>
        <h3>来源与证据</h3>{artifact.sources.map((source) => <details className="source" key={source.source_id}><summary><span>{source.citation_label}</span> {source.title}</summary><a href={source.url} target="_blank" rel="noreferrer">打开原文</a>{artifact.evidence.filter((evidence) => evidence.source_id === source.source_id).map((evidence) => <blockquote id={`evidence-${evidence.evidence_id}`} className={focusedEvidence === evidence.evidence_id ? "focused" : ""} key={evidence.evidence_id} tabIndex={-1}>{evidence.quote}</blockquote>)}</details>)}
        <p className="summary">{artifact.execution_summary.search_rounds} 轮搜索 · {artifact.execution_summary.source_count} 个来源 · {artifact.execution_summary.evidence_count} 条证据</p></>}</section>}
    <section className="panel"><h2>项目</h2><div className="project-create"><input aria-label="新项目名称" value={newProjectTitle} onChange={(event) => setNewProjectTitle(event.target.value)} placeholder="新项目名称" /><button disabled={!newProjectTitle.trim()} onClick={() => void createProject()}>创建项目</button></div>{projects.length === 0 ? <p>尚未创建项目。</p> : <ul>{projects.map((project) => <li key={project.project_id}><button className="history" onClick={() => setProjectId(project.project_id)}>{project.title}</button><small>{project.run_count} 个 Run</small></li>)}</ul>}</section>
    <section className="panel"><h2>后端研究历史</h2>{history.length === 0 ? <p>尚无研究记录。</p> : <ul>{history.map((item) => <li key={item.run_id}><button className="history" onClick={() => void openHistory(item)}>{item.question}</button><small>{item.status}</small></li>)}</ul>}</section>
    <section className="panel"><h2>Harness / MCP</h2><p>{mcpReady ? "本地 API 已公开 MCP 所需能力。启动 API 后可按 README 注册 Codex 或 Claude Code。" : "正在检查本地 MCP 能力…"}</p></section>
    <section className="panel"><h2>运行设置</h2>{settings ? <dl><dt>搜索 Provider</dt><dd>{settings.search_provider}</dd><dt>本地模型</dt><dd>{settings.ollama_chat_model}</dd><dt>Embedding</dt><dd>{settings.enable_embeddings ? "已启用" : "未启用"}</dd><dt>动态网页回退</dt><dd>{settings.enable_playwright ? "已启用" : "未启用"}</dd></dl> : <p>正在读取运行设置…</p>}</section>
  </main>;
}

createRoot(document.getElementById("root")!).render(<App />);
