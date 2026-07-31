import { useEffect, useRef, useState } from "react";

import {
  automationService,
  type ActionPlan,
  type AutomationClient,
  type AutomationHealth,
  type ExecutionRecord,
  type WatcherRecord,
} from "./AutomationService";

interface Props {
  service?: AutomationClient;
}

export function AutomationPanel({ service = automationService }: Props) {
  const [health, setHealth] = useState<AutomationHealth | null>(null);
  const [goal, setGoal] = useState("");
  const [plan, setPlan] = useState<ActionPlan | null>(null);
  const [confirmations, setConfirmations] = useState<Record<string, string>>({});
  const [execution, setExecution] = useState<ExecutionRecord | null>(null);
  const [history, setHistory] = useState<ExecutionRecord[]>([]);
  const [watchers, setWatchers] = useState<WatcherRecord[]>([]);
  const [watchPath, setWatchPath] = useState("");
  const [currentAction, setCurrentAction] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const stopEvents = useRef<null | (() => void)>(null);

  useEffect(() => {
    const controller = new AbortController();
    void Promise.all([
      service.health(controller.signal),
      service.history(controller.signal),
      service.watchers(controller.signal),
    ])
      .then(([nextHealth, nextHistory, nextWatchers]) => {
        setHealth(nextHealth);
        setHistory(nextHistory);
        setWatchers(nextWatchers);
      })
      .catch((reason: unknown) => {
        if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "Automation backend unavailable");
      });
    stopEvents.current = service.events(
      (event) => {
        if (event["event"] === "action_started" && typeof event["action_id"] === "string") {
          setCurrentAction(event["action_id"]);
        }
        if (event["event"] === "execution_finished") setCurrentAction("");
      },
      () => setError("Automation event connection unavailable."),
    );
    return () => {
      controller.abort();
      stopEvents.current?.();
    };
  }, [service]);

  const generatePlan = async () => {
    if (!goal.trim()) return;
    setBusy(true);
    setError("");
    try {
      setPlan(await service.plan(goal.trim()));
      setConfirmations({});
      setExecution(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Plan generation failed");
    } finally {
      setBusy(false);
    }
  };

  const confirmAction = async (actionId: string) => {
    if (!plan) return;
    setError("");
    try {
      const grant = await service.confirm(plan.plan_id, actionId);
      setConfirmations((current) => ({ ...current, [actionId]: grant.token }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Confirmation failed");
    }
  };

  const execute = async () => {
    if (!plan) return;
    setBusy(true);
    setError("");
    try {
      const record = await service.execute(plan.plan_id, confirmations);
      setExecution(record);
      setHistory((current) => [record, ...current.filter((item) => item.execution_id !== record.execution_id)]);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Execution failed");
    } finally {
      setBusy(false);
    }
  };

  const cancel = async () => {
    await service.cancel();
    setBusy(false);
    setCurrentAction("");
  };

  const emergencyStop = async () => {
    await service.emergencyStop();
    setBusy(false);
    setCurrentAction("");
    setError("Emergency stop activated. Pending confirmations were cleared.");
  };

  const addWatcher = async () => {
    if (!watchPath.trim()) return;
    try {
      const watcher = await service.addWatcher(watchPath.trim());
      setWatchers((current) => [...current, watcher]);
      setWatchPath("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Watcher failed");
    }
  };

  const allConfirmed =
    plan?.actions.every((action) => !action.requires_confirmation || Boolean(confirmations[action.action_id])) ?? false;

  return (
    <section className="automation-panel" aria-labelledby="automation-title">
      <header className="automation-panel__header">
        <div>
          <p className="eyebrow">OMAI SAFE AUTOMATION</p>
          <h2 id="automation-title">Plan, confirm, execute, verify</h2>
        </div>
        <button className="automation-stop" type="button" onClick={() => void emergencyStop()}>
          Emergency Stop
        </button>
      </header>

      <p className="automation-safety">
        Actions run locally from an explicit plan. Sensitive actions require exact, short-lived confirmation. Passwords, OTPs, CAPTCHA and UAC approval are blocked.
      </p>

      <div className="automation-task">
        <label>
          Task
          <textarea
            aria-label="Automation task"
            value={goal}
            onChange={(event) => setGoal(event.target.value)}
            placeholder="Example: Open http://127.0.0.1:8080"
          />
        </label>
        <button type="button" disabled={busy || !goal.trim()} onClick={() => void generatePlan()}>
          Generate Plan
        </button>
      </div>

      <div className="automation-health" aria-label="Automation health">
        <span>Browser: {health?.chromium ?? "Checking"}</span>
        <span>Desktop: {health?.pyautogui ?? "Checking"}</span>
        <span>Vision: {health?.vision ?? "Checking"}</span>
        <span>Filesystem: {health?.filesystem ?? "Checking"}</span>
      </div>

      {error ? <p className="automation-error" role="alert">{error}</p> : null}
      {currentAction ? <p role="status">Current action: {currentAction}</p> : null}

      {plan ? (
        <section className="automation-plan" data-testid="automation-plan">
          <div className="automation-plan__heading">
            <h3>Plan preview</h3>
            <strong data-risk={plan.risk_level}>{plan.risk_level} RISK</strong>
          </div>
          <p>{plan.goal}</p>
          <ol>
            {plan.actions.map((action) => (
              <li key={action.action_id}>
                <div>
                  <strong>{action.action_type.replaceAll("_", " ")}</strong>
                  <span>{action.target?.path ?? action.target?.url ?? action.target?.name ?? "Configured target"}</span>
                </div>
                <span>{action.risk_level}</span>
                {action.requires_confirmation ? (
                  confirmations[action.action_id] ? (
                    <em>Confirmed for this action</em>
                  ) : (
                    <button type="button" onClick={() => void confirmAction(action.action_id)}>Confirm exact action</button>
                  )
                ) : null}
              </li>
            ))}
          </ol>
          <div className="automation-plan__controls">
            <button type="button" disabled={busy || !allConfirmed} onClick={() => void execute()}>Execute</button>
            <button type="button" onClick={() => void cancel()}>Cancel</button>
          </div>
        </section>
      ) : null}

      {execution ? (
        <section className="automation-verification" data-testid="automation-verification">
          <h3>Verification result</h3>
          <strong>{execution.status}</strong>
          <p>{execution.summary}</p>
          <span>{execution.results.filter((item) => item.success).length}/{execution.results.length} actions verified</span>
        </section>
      ) : null}

      <details className="automation-advanced">
        <summary>Advanced settings and watched folders</summary>
        <p>Browser visibility, timeouts, retry limits, target confidence and approved roots are controlled by local backend configuration.</p>
        <div className="automation-watchers">
          <input aria-label="Watch folder" value={watchPath} onChange={(event) => setWatchPath(event.target.value)} placeholder="Approved folder path" />
          <button type="button" onClick={() => void addWatcher()}>Watch folder</button>
          <ul>
            {watchers.map((watcher) => (
              <li key={watcher.watcher_id}>
                <span>{watcher.path}</span>
                <button type="button" onClick={() => void service.removeWatcher(watcher.watcher_id).then(() => setWatchers((current) => current.filter((item) => item.watcher_id !== watcher.watcher_id)))}>Stop</button>
              </li>
            ))}
          </ul>
        </div>
      </details>

      <section className="automation-history">
        <h3>Recent executions</h3>
        {history.length ? (
          <ul>{history.slice(0, 8).map((item) => <li key={item.execution_id}><span>{item.summary || item.plan_id}</span><strong>{item.status}</strong></li>)}</ul>
        ) : <p>No automation has run yet.</p>}
      </section>
    </section>
  );
}
