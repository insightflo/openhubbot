part of '../hub_controller.dart';

/// HubBot, telephony and voice config/ops of [HubController].
extension HubControllerHubBotAndVoiceExt on HubController {
  /// Refreshes HubBot AI-brain settings without disrupting the connection.
  ///
  /// Older hubs that do not implement `/hubbot/config` fail open to the
  /// empty/built-in configuration instead of breaking the settings sheet.
  /// Fetches the HubBot config and returns whether the fetch succeeded.
  ///
  /// A failed fetch still clears local state so stale credentials never linger,
  /// but callers that gate destructive writes on load (the settings sheet)
  /// need the boolean to keep saving blocked.
  Future<bool> refreshHubBotConfig() async {
    final c = _client;
    if (c == null) return false;
    final epoch = _connectionEpoch;
    try {
      final cfg = await c.fetchHubBotConfig();
      if (epoch != _connectionEpoch) return false;
      _hubBotConfig = cfg;
      _hubBotAuthFlow = cfg.authFlow ?? _hubBotAuthFlow;
      _notify();
      return true;
    } catch (_) {
      if (epoch != _connectionEpoch) return false;
      _hubBotConfig = const HubBotConfig.empty();
      _notify();
      return false;
    }
  }

  /// Refreshes the hub snapshot. Alias kept for HubBot config/auth flows.
  Future<void> refreshSnapshot() => refresh();

  Future<HubBotConfig> saveHubBotConfig(Map<String, dynamic> changes) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final cfg = await c.saveHubBotConfig(changes);
    _hubBotConfig = cfg;
    _hubBotAuthFlow = cfg.authFlow ?? _hubBotAuthFlow;
    _notify();
    await refreshSnapshot();
    return cfg;
  }

  Future<HubBotConfig> resetHubBotConfig() async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final cfg = await c.resetHubBotConfig();
    _hubBotConfig = cfg;
    _hubBotAuthFlow = null;
    _hubBotWelcomeRequested = false;
    _notify();
    await refreshSnapshot();
    return cfg;
  }

  /// Fetches the provider-scoped model list (`GET /hubbot/models`).
  Future<HubBotProviderModelsResponse> fetchHubBotProviderModels(
    String provider, {
    String? slot,
    bool refresh = false,
  }) async {
    final c = _client;
    if (c == null) {
      final spec = hubBotFallbackProvider(provider);
      final defaultModel = spec?.defaultModel.trim() ?? '';
      return HubBotProviderModelsResponse.catalog(
        provider: provider.trim(),
        models: defaultModel.isEmpty
            ? const <HubBotProviderModelOption>[]
            : <HubBotProviderModelOption>[
                HubBotProviderModelOption(
                  id: defaultModel,
                  label: defaultModel,
                ),
              ],
      );
    }
    return c.fetchHubBotProviderModels(
      provider,
      slot: slot,
      refresh: refresh,
    );
  }

  /// Saves a provider credential into the vault without changing the active
  /// primary provider (`PUT /hubbot/providers/:id/credential`).
  Future<HubBotConfig> saveHubBotProviderCredential(
    String provider, {
    String? apiKey,
    String? baseUrl,
  }) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final cfg = await c.saveHubBotProviderCredential(
      provider,
      apiKey: apiKey,
      baseUrl: baseUrl,
    );
    _hubBotConfig = cfg;
    _notify();
    return cfg;
  }

  /// Deletes a provider credential from the vault (active or inactive).
  Future<HubBotConfig> deleteHubBotProviderCredential(String provider) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final cfg = await c.deleteHubBotProviderCredential(provider);
    _hubBotConfig = cfg;
    _notify();
    return cfg;
  }

  /// Probes the HubBot brain.
  ///
  /// [override] forwards unsaved settings-sheet form values so the test covers
  /// exactly what the user just typed (older hubs ignore it).
  Future<HubBotTestResult> testHubBotConnection({
    Map<String, dynamic>? override,
  }) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    return c.testHubBotConnection(override: override);
  }

  /// Probes the optional 2-tier decision model (`POST /hubbot/decision/test`).
  ///
  /// [override] carries the settings sheet's unsaved decision form values so the
  /// probe covers exactly what the user just typed (older hubs ignore it).
  Future<HubBotDecisionTestResult> testHubBotDecision({
    Map<String, dynamic>? override,
  }) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    return c.testHubBotDecision(override: override);
  }

  /// Loads the local System-1 decision-model status.
  ///
  /// [provider] is `local-ollama` (Ollama `/v1/systemone`) or `local-ollaya`
  /// (Ollaya `/v1/systemone`); the default keeps existing call sites working.
  /// Older hubs without `/hubbot/decision/local-status` return an unavailable
  /// status from the client, so the local model card simply hides.
  Future<HubBotLocalDecisionStatus> fetchHubBotLocalDecisionStatus({
    String provider = 'local-ollama',
  }) async {
    final c = _client;
    if (c == null) {
      return HubBotLocalDecisionStatus.unavailable(provider: provider);
    }
    return c.fetchHubBotLocalDecisionStatus(provider: provider);
  }

  /// Pulls an allowlisted local decision model after explicit user approval.
  Future<HubBotLocalDecisionStatus> installHubBotLocalDecisionModel(
    String model, {
    required bool confirmed,
    String provider = 'local-ollama',
  }) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    return c.installHubBotLocalDecisionModel(
      model,
      confirmed: confirmed,
      provider: provider,
    );
  }

  /// Fetches the proactive watchdog briefing.
  ///
  /// Older hubs without `/hubbot/briefing` return an empty briefing from the
  /// client, so this never tears down the HubBot room.
  Future<HubBotBriefing> fetchHubBotBriefing() async {
    final c = _client;
    if (c == null) return _hubBotBriefing;
    final epoch = _connectionEpoch;
    final briefing = await c.fetchHubBotBriefing();
    if (epoch != _connectionEpoch) return briefing;
    _hubBotBriefing = briefing;
    _notify();
    return briefing;
  }

  /// Runs the watchdog scan and refreshes the briefing + snapshot counters.
  Future<HubBotBriefing> triggerHubBotWatchdogScan({
    bool postToChat = true,
    bool force = true,
  }) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final epoch = _connectionEpoch;
    final briefing = await c.triggerHubBotWatchdogScan(
      postToChat: postToChat,
      force: force,
    );
    if (epoch != _connectionEpoch) return briefing;
    _hubBotBriefing = briefing;
    _notify();
    await refreshSnapshot();
    return briefing;
  }

  /// What HubBot no longer asks about; `null` when the hub has no such rules.
  Future<List<HubBotAskRule>?> fetchHubBotAskRules() async =>
      _client?.fetchHubBotAskRules();

  Future<void> setHubBotAskRule(int id, {required bool enabled}) async =>
      _client?.setHubBotAskRule(id, enabled: enabled);

  Future<void> deleteHubBotAskRule(int id) async =>
      _client?.deleteHubBotAskRule(id);

  Future<List<HubBotMemory>> fetchHubBotMemories() async {
    final c = _client;
    if (c == null) return _hubBotMemories;
    final epoch = _connectionEpoch;
    final memories = await c.fetchHubBotMemories();
    if (epoch != _connectionEpoch) return memories;
    _hubBotMemories = memories;
    _notify();
    return memories;
  }

  Future<HubBotMemory> createHubBotMemory({
    required String title,
    required String content,
    String scope = '',
  }) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final memory = await c.createHubBotMemory(
      title: title,
      content: content,
      scope: scope,
    );
    _hubBotMemories = List<HubBotMemory>.unmodifiable([
      ..._hubBotMemories,
      memory,
    ]);
    _notify();
    return memory;
  }

  Future<HubBotMemory> updateHubBotMemory(
    int id, {
    String? title,
    String? content,
    bool? active,
    String? scope,
  }) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final memory = await c.updateHubBotMemory(
      id,
      title: title,
      content: content,
      active: active,
      scope: scope,
    );
    _hubBotMemories = List<HubBotMemory>.unmodifiable([
      for (final m in _hubBotMemories)
        if (m.id == id) memory else m,
    ]);
    _notify();
    return memory;
  }

  Future<void> deleteHubBotMemory(int id) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    await c.deleteHubBotMemory(id);
    _hubBotMemories = List<HubBotMemory>.unmodifiable(
      _hubBotMemories.where((m) => m.id != id),
    );
    _notify();
  }

  /// Seeds the hub's public portable default guidelines into shared rules.
  ///
  /// Returns `null` on older hubs that predate the route (404/405/501).
  Future<HubBotSeedGuidelinesResult?> seedHubBotDefaultGuidelines() async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final result = await c.seedHubBotDefaultGuidelines();
    if (result == null) return null;
    if (result.memories.isNotEmpty) {
      _hubBotMemories = result.memories;
      _notify();
    }
    return result;
  }

  Future<List<HubBotMission>> fetchHubBotMissions() async {
    final c = _client;
    if (c == null) return _hubBotMissions;
    final epoch = _connectionEpoch;
    final missions = await c.fetchHubBotMissions();
    if (epoch != _connectionEpoch) return missions;
    _hubBotMissions = missions;
    _notify();
    return missions;
  }

  Future<HubBotMission> createHubBotMission(String goal) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final mission = await c.createHubBotMission(goal);
    _hubBotMissions = List<HubBotMission>.unmodifiable([
      mission,
      ..._hubBotMissions,
    ]);
    _notify();
    return mission;
  }

  Future<HubBotMission> launchHubBotMission(int id) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final mission = await c.launchHubBotMission(id);
    _replaceMission(mission);
    return mission;
  }

  Future<HubBotMission> cancelHubBotMission(int id) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final mission = await c.cancelHubBotMission(id);
    _replaceMission(mission);
    return mission;
  }

  void _replaceMission(HubBotMission mission) {
    _hubBotMissions = List<HubBotMission>.unmodifiable([
      for (final m in _hubBotMissions)
        if (m.id == mission.id) mission else m,
    ]);
    _notify();
  }

  /// Loads scheduled routines (`GET /hubbot/routines`).
  ///
  /// Legacy hubs answer 404/405/501: the list collapses to empty quietly so the
  /// routines tab renders its empty state instead of an error banner.
  Future<List<HubBotRoutine>> fetchHubBotRoutines() async {
    final c = _client;
    if (c == null) return _hubBotRoutines;
    final epoch = _connectionEpoch;
    try {
      final routines = await c.fetchHubBotRoutines();
      if (epoch != _connectionEpoch) return routines;
      _hubBotRoutines = routines;
      _notify();
      return routines;
    } on HubApiException catch (e) {
      if (e.statusCode == 404 || e.statusCode == 405 || e.statusCode == 501) {
        if (epoch == _connectionEpoch) {
          _hubBotRoutines = const <HubBotRoutine>[];
          _notify();
        }
        return _hubBotRoutines;
      }
      rethrow;
    }
  }

  Future<HubBotRoutine> createHubBotRoutine(
    Map<String, dynamic> payload,
  ) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final routine = await c.createHubBotRoutine(payload);
    _hubBotRoutines = List<HubBotRoutine>.unmodifiable([
      routine,
      ..._hubBotRoutines,
    ]);
    _notify();
    return routine;
  }

  Future<HubBotRoutine> updateHubBotRoutine(
    int id,
    Map<String, dynamic> patch,
  ) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final routine = await c.updateHubBotRoutine(id, patch);
    _replaceHubBotRoutine(routine);
    return routine;
  }

  Future<void> deleteHubBotRoutine(int id) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    await c.deleteHubBotRoutine(id);
    _hubBotRoutines = List<HubBotRoutine>.unmodifiable(
      _hubBotRoutines.where((r) => r.id != id),
    );
    _notify();
  }

  /// Runs one routine immediately (`POST /hubbot/routines/:id/run`).
  ///
  /// Always sends an explicit `{}` body via the API client. Other failures
  /// (HTTP/network) rethrow so the sheet can show one inline message.
  Future<HubBotRoutine> runHubBotRoutineNow(int id) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final routine = await c.runHubBotRoutineNow(id);
    _replaceHubBotRoutine(routine);
    return routine;
  }

  void _replaceHubBotRoutine(HubBotRoutine routine) {
    _hubBotRoutines = List<HubBotRoutine>.unmodifiable([
      for (final r in _hubBotRoutines)
        if (r.id == routine.id) routine else r,
    ]);
    _notify();
  }

  /// Probes the active HubBot runtime (`GET /hubbot/runtime`).
  ///
  /// Legacy hubs (404/405/501) resolve cleanly to `null` without throwing.
  Future<HubBotRuntimeStatus?> fetchHubBotRuntime() async {
    final c = _client;
    if (c == null) return _hubBotRuntime;
    final epoch = _connectionEpoch;
    try {
      final status = await c.fetchHubBotRuntime();
      if (epoch != _connectionEpoch) return status;
      _hubBotRuntime = status;
      _notify();
      return status;
    } on HubApiException catch (e) {
      if (e.statusCode == 404 || e.statusCode == 405 || e.statusCode == 501) {
        if (epoch == _connectionEpoch) {
          _hubBotRuntime = null;
          _notify();
        }
        return null;
      }
      if (e.statusCode == 503) {
        const degraded = HubBotRuntimeStatus(
          runtime: 'rust',
          rustHealthy: false,
        );
        if (epoch == _connectionEpoch) {
          _hubBotRuntime = degraded;
          _notify();
        }
        return degraded;
      }
      rethrow;
    }
  }

  /// Lists durable HubBot background jobs (`GET /hubbot/jobs`).
  ///
  /// Legacy hubs (404/405/501) collapse cleanly to an empty list without
  /// setting an error banner. Avoids calling `notifyListeners()` synchronously
  /// before the first `await` so sheets can safely invoke it inside `initState`.
  Future<List<HubBotJob>> fetchHubBotJobs({
    String? status,
    int limit = 50,
  }) async {
    final c = _client;
    if (c == null) return _hubBotJobs;
    final epoch = _connectionEpoch;
    _hubBotJobsLoading = true;
    _hubBotJobsError = null;
    try {
      final result = await c.fetchHubBotJobs(status: status, limit: limit);
      if (epoch != _connectionEpoch) return result.jobs;
      _hubBotJobs = result.jobs;
      _hubBotJobsLoading = false;
      _hubBotJobsError = null;
      _notify();
      return result.jobs;
    } on HubApiException catch (e) {
      if (e.statusCode == 404 || e.statusCode == 405 || e.statusCode == 501) {
        if (epoch == _connectionEpoch) {
          _hubBotJobs = const <HubBotJob>[];
          _hubBotJobsLoading = false;
          _hubBotJobsError = null;
          _notify();
        }
        return _hubBotJobs;
      }
      if (epoch == _connectionEpoch) {
        _hubBotJobsLoading = false;
        _hubBotJobsError = e.message;
        _notify();
      }
      rethrow;
    } catch (e) {
      if (epoch == _connectionEpoch) {
        _hubBotJobsLoading = false;
        _hubBotJobsError = e.toString();
        _notify();
      }
      rethrow;
    }
  }

  /// Rows behind the job cards, or `null` while no hub is connected. The
  /// caller keeps them, so a poll never repaints the rest of the app.
  Future<HubBotJobsResult?> fetchHubBotJobCards({int limit = 30}) async =>
      _client?.fetchHubBotJobs(limit: limit, cards: true);

  /// Sends a mid-flight steering note to an active background job
  /// (`POST /hubbot/jobs/:id/message`) and updates local state in place.
  Future<HubBotJob> messageHubBotJob(
    int jobId,
    String message, {
    bool acceptDirection = false,
  }) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final clean = message.trim();
    if (clean.isEmpty) {
      throw HubApiException('중간 지시 내용을 입력해 주세요.');
    }
    final job = await c.messageHubBotJob(
      jobId,
      clean,
      acceptDirection: acceptDirection,
    );
    _replaceHubBotJob(job);
    return job;
  }

  /// Cancels an active background job (`POST /hubbot/jobs/:id/cancel`) and
  /// updates local state in place.
  Future<HubBotJob> cancelHubBotJob(int jobId, {String? reason}) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final job = await c.cancelHubBotJob(jobId, reason: reason);
    _replaceHubBotJob(job);
    return job;
  }

  void _replaceHubBotJob(HubBotJob job) {
    HubBotJob? previous;
    var replaced = false;
    final next = <HubBotJob>[];
    for (final existing in _hubBotJobs) {
      if (existing.id == job.id) {
        previous = existing;
        replaced = true;
        next.add(job);
      } else {
        next.add(existing);
      }
    }
    if (!replaced) {
      next.insert(0, job);
    }
    _hubBotJobs = List<HubBotJob>.unmodifiable(next);
    final rt = _hubBotRuntime;
    if (rt != null &&
        previous != null &&
        previous.normalizedStatus != job.normalizedStatus) {
      var queued = rt.queuedJobs;
      var running = rt.runningJobs;
      if (previous.isQueued && queued > 0) queued--;
      if (previous.isRunning && running > 0) running--;
      if (job.isQueued) queued++;
      if (job.isRunning) running++;
      _hubBotRuntime = rt.copyWith(
        queuedJobs: queued,
        runningJobs: running,
        activeJobs: queued + running,
      );
    }
    _notify();
  }

  /// Loads the built-in skill pack.
  ///
  /// Older hubs without `/hubbot/skills` return an empty list, so this never
  /// surfaces an error SnackBar when the settings sheet opens.
  Future<List<HubBotSkill>> loadHubBotSkills() async {
    final c = _client;
    if (c == null) return _hubBotSkills;
    final epoch = _connectionEpoch;
    try {
      final skills = await c.fetchHubBotSkills();
      if (epoch != _connectionEpoch) return skills;
      _hubBotSkills = skills;
      _notify();
      return skills;
    } catch (_) {
      return _hubBotSkills;
    }
  }

  /// Enables/disables one built-in skill, optimistically then persisted.
  Future<List<HubBotSkill>> toggleHubBotSkill(String id, bool enabled) async {
    _hubBotSkills = List<HubBotSkill>.unmodifiable([
      for (final skill in _hubBotSkills)
        if (skill.id == id) skill.copyWith(enabled: enabled) else skill,
    ]);
    _notify();
    final c = _client;
    if (c == null || id.trim().isEmpty) return _hubBotSkills;
    final epoch = _connectionEpoch;
    try {
      final skills = await c.updateHubBotSkills([
        for (final skill in _hubBotSkills)
          if (skill.enabled) skill.id,
      ]);
      if (epoch != _connectionEpoch) return skills;
      // An empty payload means the hub does not implement the route; keep the
      // optimistic local state instead of wiping the list.
      if (skills.isNotEmpty) {
        _hubBotSkills = skills;
        _notify();
      }
    } catch (_) {
      // Keep the optimistic state; the next load reconciles with the hub.
    }
    return _hubBotSkills;
  }

  /// Runs a Dreaming consolidation.
  ///
  /// `dry_run` is always sent explicitly so real consolidation never degrades
  /// to a preview when the flag would otherwise be omitted.
  Future<HubBotDreamResult?> runHubBotDream({bool dryRun = false}) async {
    final c = _client;
    if (c == null) return _lastHubBotDream;
    final epoch = _connectionEpoch;
    final result = await c.runHubBotDream(dryRun: dryRun);
    if (result == null) return null;
    if (epoch != _connectionEpoch) return result;
    _lastHubBotDream = result;
    _notify();
    return result;
  }

  /// Loads RRSI proposals; empty and silent on older hubs.
  Future<List<HubBotEvolution>> loadHubBotEvolutions() async {
    final c = _client;
    if (c == null) return _hubBotEvolutions;
    final epoch = _connectionEpoch;
    try {
      final evolutions = await c.fetchHubBotEvolutions();
      if (epoch != _connectionEpoch) return evolutions;
      _hubBotEvolutions = evolutions;
      _notify();
      return evolutions;
    } catch (_) {
      return _hubBotEvolutions;
    }
  }

  /// Accepts/rejects/prunes one RRSI proposal.
  Future<HubBotEvolution?> decideHubBotEvolution(
    int id,
    String decision,
  ) async {
    final c = _client;
    if (c == null) return null;
    final epoch = _connectionEpoch;
    final updated = await c.decideHubBotEvolution(id, decision);
    if (updated == null) return null;
    if (epoch != _connectionEpoch) return updated;
    _hubBotEvolutions = List<HubBotEvolution>.unmodifiable([
      for (final e in _hubBotEvolutions)
        if (e.id == updated.id) updated else e,
    ]);
    _notify();
    return updated;
  }

  Future<HubBotAuthFlow> startHubBotAuth(String provider) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final flow = await c.startHubBotAuth(provider);
    _hubBotAuthFlow = flow;
    _notify();
    return flow;
  }

  Future<HubBotAuthFlow> fetchHubBotAuthStatus({String? flowId}) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final flow = await c.fetchHubBotAuthStatus(
      flowId: flowId ?? _hubBotAuthFlow?.flowId,
    );
    _hubBotAuthFlow = flow;
    _notify();
    if (flow.authorized) {
      await refreshHubBotConfig();
      await refreshSnapshot();
    }
    return flow;
  }

  Future<HubBotAuthFlow> submitHubBotAuthCode(
    String flowId,
    String code,
  ) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final flow = await c.submitHubBotAuthCode(flowId, code);
    _hubBotAuthFlow = flow;
    _notify();
    if (flow.authorized) {
      await refreshHubBotConfig();
      await refreshSnapshot();
    }
    return flow;
  }

  Future<HubBotAuthFlow> cancelHubBotAuth(String flowId) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final flow = await c.cancelHubBotAuth(flowId);
    _hubBotAuthFlow = flow;
    _notify();
    return flow;
  }

  Future<HubBotAuthFlow> signOutHubBotAuth(String provider) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final flow = await c.signOutHubBotAuth(provider);
    _hubBotAuthFlow = null;
    _notify();
    await refreshHubBotConfig();
    await refreshSnapshot();
    return flow;
  }

  /// Seeds the HubBot welcome/onboarding choices exactly once per session.
  ///
  /// [ChatRoomScreen] calls this when opening `direct:hubbot` with zero cached
  /// messages, so it must be idempotent and must not throw into the UI.
  Future<void> ensureHubBotWelcome() async {
    if (_hubBotWelcomeRequested) return;
    final c = _client;
    if (c == null) return;
    _hubBotWelcomeRequested = true;
    try {
      final result = await c.triggerHubBotWelcome();
      final seeded = result['seeded'] != false && result['ok'] != false;
      if (seeded) {
        await loadRoomInitial('direct:hubbot');
        await refreshSnapshot();
      }
    } catch (_) {
      // Allow a later retry (e.g. transient reconnect) without spamming now.
      _hubBotWelcomeRequested = false;
    }
  }

  /// Refreshes 010 telephony bridge settings without disrupting connection.
  ///
  /// Older hubs do not implement `/api/telephony/config` yet; their 404 is
  /// intentionally fail-open and becomes the empty/disabled configuration.
  Future<void> refreshTelephonyConfig() async {
    final c = _client;
    if (c == null) return;
    final epoch = _connectionEpoch;
    try {
      final cfg = await c.fetchTelephonyConfig();
      if (epoch != _connectionEpoch) return;
      _telephonyConfig = cfg;
      _notify();
    } catch (_) {
      if (epoch != _connectionEpoch) return;
      _telephonyConfig = const TelephonyConfig.empty();
    }
  }

  Future<TelephonyConfig> saveTelephonyConfig({
    bool? enabled,
    String? defaultPeerId,
    int? maxPerHour,
    List<String>? allowedNumbers,
    bool rotateSecret = false,
  }) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final cfg = await c.saveTelephonyConfig(
      enabled: enabled,
      defaultPeerId: defaultPeerId,
      maxPerHour: maxPerHour,
      allowedNumbers: allowedNumbers,
      rotateSecret: rotateSecret,
    );
    _telephonyConfig = cfg;
    _notify();
    return cfg;
  }

  Future<TelephonyConfig> rotateTelephonySecret() async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final cfg = await c.saveTelephonyConfig(rotateSecret: true);
    _telephonyConfig = cfg;
    _notify();
    return cfg;
  }

  Future<String> revealTelephonySecret() async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final secret = await c.revealTelephonySecret();
    if (secret.trim().isNotEmpty) {
      _telephonyConfig = _telephonyConfig.copyWith(revealedSecret: secret);
      _notify();
    }
    return secret;
  }

  void clearRevealedTelephonySecret({bool notify = true}) {
    if (_telephonyConfig.revealedSecret == null) return;
    _telephonyConfig = _telephonyConfig.copyWith(revealedSecret: null);
    if (notify) {
      _notify();
    }
  }

  Future<TelephonyConfig> clearTelephonyConfig() async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final cfg = await c.clearTelephonyConfig();
    _telephonyConfig = cfg;
    _notify();
    return cfg;
  }

  Future<Map<String, dynamic>> sendTelephonyTestAlert() async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final result = await c.sendTelephonyTestAlert();
    unawaited(refreshTelephonyConfig());
    return result;
  }

  Future<VoiceSttConfig> saveVoiceConfig({
    String provider = '',
    String directApiKey = '',
    String directModel = '',
    String ttsProvider = '',
    String ttsApiKey = '',
    String ttsModel = '',
    String ttsVoice = '',
    String url = '',
    String apiKey = '',
    String apiSecret = '',
    String model = 'deepgram/nova-3',
    String language = 'ko',
  }) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final cfg = await c.saveVoiceConfig(
      provider: provider,
      directApiKey: directApiKey,
      directModel: directModel,
      ttsProvider: ttsProvider,
      ttsApiKey: ttsApiKey,
      ttsModel: ttsModel,
      ttsVoice: ttsVoice,
      url: url,
      apiKey: apiKey,
      apiSecret: apiSecret,
      model: model,
      language: language,
    );
    _voiceConfig = cfg;
    _notify();
    return cfg;
  }

  Future<VoiceTestResult> testTtsConfig({
    String ttsProvider = '',
    String ttsApiKey = '',
    String ttsModel = '',
    String ttsVoice = '',
    String sttProvider = '',
    String directApiKey = '',
  }) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    return c.testTtsConfig(
      ttsProvider: ttsProvider,
      ttsApiKey: ttsApiKey,
      ttsModel: ttsModel,
      ttsVoice: ttsVoice,
      sttProvider: sttProvider,
      directApiKey: directApiKey,
    );
  }

  Future<Uint8List> synthesizeSpeechBytes(
    String text, {
    String language = 'ko-KR',
    String? peerId,
    String? voice,
  }) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    return c.synthesizeSpeechBytes(
      text,
      language: language,
      peerId: peerId,
      voice: voice,
    );
  }

  Future<VoiceCatalog> fetchVoiceCatalog() async {
    final c = _client;
    if (c == null) return const VoiceCatalog();
    return c.fetchVoiceCatalog();
  }

  Future<VoiceCallToken> requestVoiceCallToken(
    String peerId, {
    String? roomId,
    String? language,
  }) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    return c.requestVoiceCallToken(peerId, roomId: roomId, language: language);
  }

  Future<VoiceSttConfig> clearVoiceConfig() async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final cfg = await c.clearVoiceConfig();
    _voiceConfig = cfg;
    _notify();
    return cfg;
  }

  Future<VoiceTestResult> testVoiceConfig({
    String provider = '',
    String directApiKey = '',
    String directModel = '',
    String url = '',
    String apiKey = '',
    String apiSecret = '',
    String model = '',
    String language = '',
  }) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    final res = await c.testVoiceConfig(
      provider: provider,
      directApiKey: directApiKey,
      directModel: directModel,
      url: url,
      apiKey: apiKey,
      apiSecret: apiSecret,
      model: model,
      language: language,
    );
    _voiceConfig = VoiceSttConfig(
      provider: _voiceConfig.provider,
      directSttEnabled: _voiceConfig.directSttEnabled,
      directProvider: _voiceConfig.directProvider,
      directApiKeySet: _voiceConfig.directApiKeySet,
      directApiKeyHint: _voiceConfig.directApiKeyHint,
      directModel: _voiceConfig.directModel,
      livekitEnabled: _voiceConfig.livekitEnabled,
      workerOnline: res.workerOnline,
      url: _voiceConfig.url,
      model: _voiceConfig.model,
      language: _voiceConfig.language,
      agentName: res.agentName.isNotEmpty
          ? res.agentName
          : _voiceConfig.agentName,
      apiKeySet: _voiceConfig.apiKeySet,
      apiSecretSet: _voiceConfig.apiSecretSet,
      apiKeyHint: _voiceConfig.apiKeyHint,
      source: _voiceConfig.source,
    );
    _notify();
    return res;
  }

  Future<String> transcribeAudioBytes(
    Uint8List bytes, {
    String mimeType = 'audio/mp4',
    String language = 'ko',
  }) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    return c.transcribeAudioBytes(
      bytes,
      mimeType: mimeType,
      language: language,
    );
  }

  Future<LiveKitVoiceToken> requestLiveKitVoiceToken({
    String language = 'ko',
    String? roomId,
  }) async {
    final c = _client;
    if (c == null) {
      throw HubApiException('연결된 허브가 없습니다.');
    }
    return c.fetchLiveKitVoiceToken(language: language, roomId: roomId);
  }
}
