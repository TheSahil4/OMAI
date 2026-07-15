// @ts-nocheck -- public contracts are declared in types.ts; runtime adapters are intentionally injectable.
import { requestAI } from "../api";

export const ROUTE_RESULTS = Object.freeze({
  DEGRADED: "DEGRADED_SERVICE",
  COMPLETED: "COMPLETED",
  CANCELLED: "CANCELLED",
});

export class HybridRouter {
  /** @param {{systemLog: import("./SystemLog").SystemLog, health?: Function, invoke?: Function, queueThreshold?: number, pressureThreshold?: number, localContextLimit?: number, timeoutMs?: number}} options */
  constructor({
    systemLog,
    health = null,
    invoke = null,
    queueThreshold = 8,
    pressureThreshold = 0.85,
    latencyThresholdMs = 15_000,
    localContextLimit = 32_768,
    timeoutMs = 45_000,
  }) {
    this.systemLog = systemLog;
    this.queueThreshold = queueThreshold;
    this.pressureThreshold = pressureThreshold;
    this.latencyThresholdMs = latencyThresholdMs;
    this.localContextLimit = localContextLimit;
    this.timeoutMs = timeoutMs;
    this.health =
      health ??
      ((provider, signal) =>
        requestAI(`/health/${provider}`, { signal, timeoutMs: 2_000 }));
    this.invoke =
      invoke ??
      ((provider, body, signal) =>
        requestAI(`/inference/${provider}`, {
          method: "POST",
          body,
          signal,
          timeoutMs,
        }));
  }

  async checkLocalServiceHealth(signal) {
    try {
      return await this.health("local", signal);
    } catch (error) {
      this.systemLog.failure("local_inference_health_failed", error, {
        provider: "local",
      });
      return { service_status: "UNAVAILABLE", can_accept: false };
    }
  }
  async checkCloudServiceHealth(signal) {
    try {
      return await this.health("cloud", signal);
    } catch (error) {
      this.systemLog.failure("cloud_inference_health_failed", error, {
        provider: "cloud",
      });
      return { service_status: "UNAVAILABLE", can_accept: false };
    }
  }

  async evaluateRoute(request, context = {}) {
    const [local, cloud] = await Promise.all([
      this.checkLocalServiceHealth(context.signal),
      this.checkCloudServiceHealth(context.signal),
    ]);
    const classification =
      /\b(code|function|class|debug|typescript|python|sql)\b/i.test(
        request.prompt,
      )
        ? "coding"
        : "general";
    const localAllowed =
      context.routingPreference !== "cloud" &&
      context.privacyPreference !== "cloud_only";
    const cloudAllowed =
      !context.offlineOnly &&
      context.routingPreference !== "local" &&
      context.costPolicy !== "local_only";
    const exceedsLocal =
      Number(context.requiredContextTokens ?? request.contextTokens ?? 0) >
      this.localContextLimit;
    const capabilities = Array.isArray(local.capabilities)
      ? local.capabilities
      : [];
    const unsupported =
      capabilities.length > 0 &&
      !capabilities.includes(classification) &&
      !capabilities.includes("inference");
    const complexForLocal =
      context.complexity === "high" && context.routingPreference !== "local";
    const serviceReady =
      local.service_ready === true || local.service_status === "READY";
    const activationRequired = serviceReady && local.inference_ready !== true;
    const overloaded =
      Number(local.queue_depth ?? Infinity) >= this.queueThreshold ||
      Number(local.estimated_vram_pressure ?? 0) >= this.pressureThreshold ||
      Number(local.recent_latency_ms ?? 0) >= this.latencyThresholdMs ||
      (!activationRequired && local.can_accept !== true) ||
      !serviceReady;
    if (
      localAllowed &&
      !exceedsLocal &&
      !unsupported &&
      !complexForLocal &&
      !overloaded
    )
      return {
        provider: "local",
        reason: activationRequired
          ? "LOCAL_MODEL_ACTIVATION_REQUIRED"
          : "LOCAL_CAPACITY_AVAILABLE",
        classification,
        local,
        cloud,
      };
    if (
      cloudAllowed &&
      cloud.can_accept === true &&
      cloud.service_status === "READY"
    )
      return {
        provider: "cloud",
        reason: exceedsLocal
          ? "LOCAL_CONTEXT_EXCEEDED"
          : unsupported || complexForLocal
            ? "LOCAL_CAPABILITY_EXCEEDED"
            : "LOCAL_CAPACITY_UNAVAILABLE",
        classification,
        local,
        cloud,
      };
    return {
      provider: null,
      reason: "NO_PROVIDER_AVAILABLE",
      classification,
      local,
      cloud,
    };
  }

  async dispatch(request, context = {}) {
    const startedAt = performance.now();
    const decision = await this.evaluateRoute(request, context);
    this.recordRoutingDecision(decision, 0, false);
    if (!decision.provider)
      return {
        status: ROUTE_RESULTS.DEGRADED,
        requestId: request.requestId,
        retryable: request.idempotent === true,
      };
    const controller = new AbortController();
    const signal = context.signal
      ? AbortSignal.any([
          context.signal,
          controller.signal,
          AbortSignal.timeout(this.timeoutMs),
        ])
      : AbortSignal.any([
          controller.signal,
          AbortSignal.timeout(this.timeoutMs),
        ]);
    try {
      const result = await this.invoke(
        decision.provider,
        {
          request_id: request.requestId,
          prompt: request.prompt,
          model: request.model,
          max_tokens: request.maxTokens ?? 1024,
          idempotent: request.idempotent !== false,
        },
        signal,
      );
      this.recordRoutingDecision(
        decision,
        performance.now() - startedAt,
        false,
      );
      return {
        status: ROUTE_RESULTS.COMPLETED,
        provider: decision.provider,
        ...result,
      };
    } catch (error) {
      const cancelled = signal.aborted;
      this.systemLog.failure("inference_dispatch_failed", error, {
        provider: decision.provider,
        requestId: request.requestId,
        cancelled,
      });
      return {
        status: cancelled ? ROUTE_RESULTS.CANCELLED : ROUTE_RESULTS.DEGRADED,
        requestId: request.requestId,
        retryable: request.idempotent === true,
      };
    }
  }

  recordRoutingDecision(decision, latency, fallbackUsed) {
    this.systemLog.write("routing_decision", {
      provider: decision.provider ?? "none",
      reason: decision.reason,
      classification: decision.classification,
      latencyMs: Math.round(latency),
      fallbackUsed,
    });
  }
}
