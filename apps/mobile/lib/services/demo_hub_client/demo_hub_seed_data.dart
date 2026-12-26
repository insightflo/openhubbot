part of '../demo_hub_client.dart';

extension _DemoHubSeedDataPart on DemoHubApiClient {
  void _seedVaultInitialData() {
    _vaultConfigured = true;
    _activeVaultAdminToken = null;
    _vaultEntries.clear();
    _vaultBotKeys.clear();
    _vaultLeases.clear();
    _vaultAudit.clear();
    final now = _nowIso();
    _vaultEntries['stripe_key'] = VaultEntry(
      id: '1',
      name: 'stripe_key',
      label: 'Stripe live key',
      kind: 'api_key',
      serviceHint: 'Stripe',
      hint: 'sk_live_...',
      allowedBots: const <String>['hubbot'],
      allowProxy: true,
      allowLease: false,
      createdAt: now,
      updatedAt: now,
    );
    _vaultEntries['github_token'] = VaultEntry(
      id: '2',
      name: 'github_token',
      label: 'GitHub deploy token',
      kind: 'api_key',
      serviceHint: 'GitHub',
      hint: 'ghp_...',
      allowedBots: const <String>['builder'],
      allowProxy: false,
      allowLease: true,
      createdAt: now,
      updatedAt: now,
    );
    _nextVaultEntrySeq = 3;
    _nextVaultBotKeySeq = 2;
    _nextVaultAuditSeq = 4;
    _vaultBotKeys.add(
      VaultBotKey(
        id: 'bk_1',
        botId: 'hubbot',
        label: 'HubBot demo key',
        createdAt: now,
        lastUsedAt: now,
      ),
    );
    final leaseId1 = 'lease_${_nextVaultLeaseSeq++}';
    _vaultLeases.add(
      VaultLease(
        id: leaseId1,
        entryName: 'github_token',
        botId: 'builder',
        ttlSeconds: 300,
        reason: 'Deploy hotfix',
        status: 'active',
        createdAt: now,
        expiresAt: _isoOffset(const Duration(minutes: 5)),
      ),
    );
    final leaseId2 = 'lease_${_nextVaultLeaseSeq++}';
    _vaultLeases.add(
      VaultLease(
        id: leaseId2,
        entryName: 'stripe_key',
        botId: 'scout',
        ttlSeconds: 60,
        reason: 'Old pricing lookup',
        status: 'revoked',
        createdAt: now,
        expiresAt: now,
        revokedAt: now,
      ),
    );
    _vaultAudit.addAll(const <VaultAuditEntry>[
      VaultAuditEntry(
        id: 'audit_1',
        action: 'entry_created',
        entryName: 'stripe_key',
        actor: 'admin',
        detail: 'Stripe live key added',
      ),
      VaultAuditEntry(
        id: 'audit_2',
        action: 'lease_issued',
        entryName: 'github_token',
        botId: 'builder',
        actor: 'admin',
        detail: 'ttl=300s',
      ),
      VaultAuditEntry(
        id: 'audit_3',
        action: 'lease_revoked',
        entryName: 'stripe_key',
        botId: 'scout',
        actor: 'admin',
        detail: 'Revoked by admin',
      ),
    ]);
  }

  void _vaultAuditLog({
    required String action,
    String entryName = '',
    String botId = '',
    String actor = 'admin',
    String detail = '',
  }) {
    _vaultAudit.insert(
      0,
      VaultAuditEntry(
        id: 'audit_${_nextVaultAuditSeq++}',
        action: action,
        entryName: entryName,
        botId: botId,
        actor: actor,
        detail: detail,
        createdAt: _nowIso(),
      ),
    );
  }

  String _requireDemoVaultToken(String? token) {
    final normalized = token?.trim() ?? '';
    if (!_vaultConfigured) {
      throw HubApiException(
        '비밀값 보관함이 설정되지 않았습니다.',
        statusCode: 400,
      );
    }
    if (_activeVaultAdminToken == null ||
        normalized != _activeVaultAdminToken) {
      throw HubApiException(
        '볼트가 잠겨 있습니다.',
        statusCode: 403,
        errorCode: 'vault_human_auth_required',
      );
    }
    return normalized;
  }

  void _seedInitialData() {
    _voiceConfig = VoiceSttConfig(
      provider: 'none',
      ttsProvider: 'device',
      ttsEnabled: false,
      language: korean ? 'ko' : 'en',
      source: 'demo',
    );
    _telephonySecret = null;
    _telephonySecretSeq = 0;
    _telephonyTestSeq = 0;
    _telephonyDeliveriesLastHour = 0;
    _telephonyConfig = const TelephonyConfig.empty();

    _hubBotInfo = HubBotInfo(
      displayName: _t('허브봇', 'HubBot'),
      summary: _t(
        '내 봇·업무·설정을 안내하는 기본 내장 AI',
        'Built-in AI guide for bots, tasks & settings',
      ),
      mode: 'autonomous',
      provider: 'chatgpt-sub',
      authType: 'subscription',
      model: 'gpt-5.2',
      configured: true,
      activity: 'idle',
      avatarId: 'spark',
      proactiveWatchdog: true,
      stallThresholdMinutes: 15,
      needsYouCount: 1,
      activeMemoriesCount: 1,
      runningMissionsCount: 0,
      enabledSkills: const [
        'pstack',
        'neverstuck',
        'mistology',
        'dreaming',
        'rrsi',
      ],
      lastDreamAt: DateTime.now()
          .toUtc()
          .subtract(const Duration(hours: 6))
          .millisecondsSinceEpoch,
      pendingEvolutionsCount: 1,
      lastMessage: HubBotLastMessage(
        id: 0,
        fromId: 'hubbot',
        text: _t(
          '안녕하세요! 허브봇입니다. 무엇을 도와드릴까요?',
          'Hi, I am HubBot. How can I help?',
        ),
        createdAt: _nowIso(),
      ),
    );
    _hubBotConfig = HubBotConfig(
      configured: true,
      mode: 'autonomous',
      provider: 'chatgpt-sub',
      authType: 'subscription',
      model: 'gpt-5.2',
      confirmBeforeAction: true,
      autoWelcome: true,
      proactiveWatchdog: true,
      stallThresholdMinutes: 15,
      systemPrompt: _t(
        '간결하고 친절하게 한국어로 안내합니다.',
        'Be concise, friendly and helpful.',
      ),
      defaultGuidelines: kDemoHubBotDefaultGuidelines,
      defaultSystemPrompt: _t(
        '공용 기본 운영 지침을 항상 따르고, 확실하지 않은 내용은 확인된 근거와 함께 안내합니다.',
        'Always follow the shared default operating guidelines and ground uncertain claims in verified evidence.',
      ),
      providers: const [
        HubBotProviderSpec(
          id: 'chatgpt-sub',
          label: 'ChatGPT 구독',
          authType: 'subscription',
          defaultModel: 'gpt-5.2',
        ),
        HubBotProviderSpec(
          id: 'claude-sub',
          label: 'Claude 구독',
          authType: 'subscription',
          defaultModel: 'claude-sonnet-4.6',
        ),
        HubBotProviderSpec(
          id: 'gemini-sub',
          label: 'Gemini 구독',
          authType: 'subscription',
          defaultModel: 'gemini-2.5-pro',
        ),
        HubBotProviderSpec(
          id: 'grok-sub',
          label: 'Grok 구독',
          authType: 'subscription',
          defaultModel: 'grok-4',
        ),
        HubBotProviderSpec(
          id: 'ocx-proxy',
          label: 'OpenCodex (ocx) 로컬 게이트웨이',
          authType: 'subscription',
          baseUrl: 'http://127.0.0.1:8080/v1',
          defaultModel: 'glm-zcode/glm-5.3',
        ),
        HubBotProviderSpec(
          id: 'oauth-bearer',
          label: 'OAuth 토큰 직접 연결',
          authType: 'oauth',
        ),
        HubBotProviderSpec(
          id: 'openai',
          label: 'OpenAI',
          authType: 'api_key',
          baseUrl: 'https://api.openai.com/v1',
          defaultModel: 'gpt-5.2',
        ),
        HubBotProviderSpec(
          id: 'anthropic',
          label: 'Anthropic',
          authType: 'api_key',
          baseUrl: 'https://api.anthropic.com/v1',
          defaultModel: 'claude-sonnet-4.6',
        ),
        HubBotProviderSpec(
          id: 'gemini',
          label: 'Gemini',
          authType: 'api_key',
          baseUrl: 'https://generativelanguage.googleapis.com/v1beta/openai',
          defaultModel: 'gemini-2.5-flash',
        ),
        HubBotProviderSpec(
          id: 'zai',
          label: 'Z.AI · GLM Coding Plan',
          authType: 'api_key',
          baseUrl: 'https://api.z.ai/api/coding/paas/v4',
          defaultModel: 'glm-5.3',
        ),
        HubBotProviderSpec(
          id: 'zhipu-bigmodel',
          label: 'Zhipu BigModel',
          authType: 'api_key',
          baseUrl: 'https://open.bigmodel.cn/api/paas/v4',
          defaultModel: 'glm-4.6',
        ),
        HubBotProviderSpec(
          id: 'xai',
          label: 'xAI Grok',
          authType: 'api_key',
          baseUrl: 'https://api.x.ai/v1',
          defaultModel: 'grok-4',
        ),
        HubBotProviderSpec(
          id: 'deepseek',
          label: 'DeepSeek',
          authType: 'api_key',
          baseUrl: 'https://api.deepseek.com/v1',
          defaultModel: 'deepseek-chat',
        ),
        HubBotProviderSpec(
          id: 'moonshot',
          label: 'Moonshot Kimi',
          authType: 'api_key',
          baseUrl: 'https://api.moonshot.cn/v1',
          defaultModel: 'kimi-k2-0905-preview',
        ),
        HubBotProviderSpec(
          id: 'kimi-coding',
          label: 'Kimi Coding Plan',
          authType: 'api_key',
          baseUrl: 'https://api.kimi.com/coding/v1',
          defaultModel: 'kimi-k2-turbo-preview',
        ),
        HubBotProviderSpec(
          id: 'qwen-cloud',
          label: 'Qwen Cloud',
          authType: 'api_key',
          baseUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
          defaultModel: 'qwen3-coder-plus',
        ),
        HubBotProviderSpec(
          id: 'minimax',
          label: 'MiniMax',
          authType: 'api_key',
          baseUrl: 'https://api.minimax.io/v1',
          defaultModel: 'MiniMax-M2',
        ),
        HubBotProviderSpec(
          id: 'groq',
          label: 'Groq',
          authType: 'api_key',
          baseUrl: 'https://api.groq.com/openai/v1',
          defaultModel: 'llama-3.3-70b-versatile',
        ),
        HubBotProviderSpec(
          id: 'cerebras',
          label: 'Cerebras',
          authType: 'api_key',
          baseUrl: 'https://api.cerebras.ai/v1',
          defaultModel: 'llama-3.3-70b',
        ),
        HubBotProviderSpec(
          id: 'openrouter',
          label: 'OpenRouter',
          authType: 'api_key',
          baseUrl: 'https://openrouter.ai/api/v1',
          defaultModel: 'openai/gpt-4.1-mini',
        ),
        HubBotProviderSpec(
          id: 'ollama',
          label: 'Ollama (로컬)',
          authType: 'api_key',
          baseUrl: 'http://localhost:11434/v1',
          defaultModel: 'llama3.1',
          requiresBaseUrl: true,
        ),
        HubBotProviderSpec(
          id: 'anthropic-compat',
          label: 'Anthropic 호환 (Custom)',
          authType: 'api_key',
          baseUrl: 'https://api.anthropic.com/v1',
          defaultModel: 'claude-sonnet-4.6',
          requiresBaseUrl: true,
        ),
        HubBotProviderSpec(
          id: 'openai-compat',
          label: 'Custom OpenAI 호환',
          authType: 'api_key',
          baseUrl: '',
          defaultModel: '',
          requiresBaseUrl: true,
        ),
      ],
      cliStatus: const [
        HubBotCliStatus(
          id: 'claude',
          label: 'Claude Code CLI',
          installed: true,
          authenticated: true,
          version: '2.1.0',
        ),
        HubBotCliStatus(
          id: 'codex',
          label: 'Codex CLI',
          installed: true,
          authenticated: false,
          version: '0.9.4',
        ),
        HubBotCliStatus(id: 'grok', label: 'Grok CLI'),
      ],
    );

    final now = _nowIso();

    _hubBotBriefing = HubBotBriefing(
      generatedAt: now,
      summary: _t(
        '결제 승인 1건이 대기 중이고, 모든 봇이 정상입니다.',
        '1 approval is waiting and every bot looks healthy.',
      ),
      needsYouCount: 1,
      pendingApprovals: [
        _t('결제 승인: 이번 달 호스팅 비용', 'Approval: this month hosting cost'),
      ],
      stallThresholdMinutes: 15,
    );
    _hubBotMemories.add(
      HubBotMemory(
        id: _nextMemoryId++,
        title: _t('승인 기준', 'Approval policy'),
        content: _t(
          '10만원 이상 결제는 반드시 사람이 승인한다.',
          'Any payment over 100k KRW needs human approval.',
        ),
        active: true,
        scope: 'shared',
        createdAt: now,
        updatedAt: now,
      ),
    );
    _hubBotSkills.addAll(const [
      HubBotSkill(
        id: 'pstack',
        name: 'pstack (품질·병렬 실행 규율)',
        category: 'execution',
        license: 'MIT',
        sourceUrl: 'https://github.com/cursor/plugins/tree/main/pstack',
        summary: '근본 원인 우선, 파급 범위 확인, 위임 작업의 명시적 검증 기준, 반복 교훈의 구조화.',
        enabled: true,
      ),
      HubBotSkill(
        id: 'neverstuck',
        name: 'NeverStuck (반복 막힘·루프 탈출)',
        category: 'reliability',
        license: 'MIT',
        sourceUrl: 'https://github.com/chldbwnstm/NeverStuck',
        summary: '2회 이상 실패/정체 시 원인 메커니즘 진단, 경쟁 가설, 반증 가능한 실험 1개 후 재시도.',
        enabled: true,
      ),
      HubBotSkill(
        id: 'mistology',
        name: 'MISTOLOGY (오답 온톨로지·검증 기억)',
        category: 'memory',
        license: 'Apache-2.0',
        sourceUrl: 'https://github.com/chldbwnstm/mistology',
        summary:
            '검증된 교훈만 저장(evidence+verified), supersede 버전관리, 1~2홉 태그 프리플라이트.',
        enabled: true,
      ),
      HubBotSkill(
        id: 'dreaming',
        name: 'Dreaming (유휴 기억 통합·패턴 정제)',
        category: 'memory',
        license: 'Clean-room (AGPL-3.0)',
        sourceUrl: 'https://github.com/insightflo/peers-bridge',
        summary: '유휴/요청 시 최근 메시지·업무·승인·기억을 스캔해 중복·모순·정체 패턴을 정리하고 감사 기록.',
        enabled: true,
      ),
      HubBotSkill(
        id: 'rrsi',
        name: 'RRSI (정규화 자기진화 하네스)',
        category: 'governance',
        license: 'Apache-2.0',
        sourceUrl: 'https://github.com/google-research/rrsi',
        summary:
            '하네스 자기개선 로그: 라운드당 제안 2개 상한, SHA-256 시도집합 중복 차단, 비평가 안전/누출 심사.',
        enabled: true,
      ),
    ]);
    _lastHubBotDream = HubBotDreamResult(
      runId: 1,
      dryRun: false,
      scannedMessages: 12,
      scannedTasks: 4,
      scannedApprovals: 1,
      scannedMemories: 1,
      duplicatesFound: 1,
      mergedCount: 1,
      contradictionsFound: 0,
      staleRules: 0,
      patternsExtracted: 2,
      summary: _t(
        '중복 기억 1건을 병합하고 반복 패턴 2개를 추출했습니다.',
        'Merged 1 duplicate memory and extracted 2 recurring patterns.',
      ),
      lastDreamAt: DateTime.now()
          .toUtc()
          .subtract(const Duration(hours: 6))
          .millisecondsSinceEpoch,
    );
    _hubBotEvolutions.add(
      HubBotEvolution(
        id: _nextEvolutionId++,
        component: 'memory',
        hypothesis: _t(
          '승인 기준을 "10만원 이상 결제"로 통일하면 규칙 중복이 줄어든다.',
          'Unifying the approval rule at "payments over 100k KRW" removes duplicates.',
        ),
        hypothesisHash: 'a1b2c3d4e5f60718',
        diffSummary: _t('공유 규칙 2건을 1건으로 병합', 'Merge 2 shared rules into 1'),
        evidence: _t('최근 승인 3건이 모두 동일 기준', '3 recent approvals share one rule'),
        scoreBefore: 0.62,
        scoreAfter: 0.78,
        status: 'proposed',
        criticNote: _t('안전 심사 통과', 'Safety screen passed'),
        createdAt: now,
      ),
    );
    _hubBotMissions.add(
      HubBotMission(
        id: _nextMissionId++,
        goal: _t('이번 주 봇 알림 정리', 'Tidy up bot alerts this week'),
        status: 'planned',
        summary: _t(
          '쌓인 알림을 분류하고 오래된 알림을 정리합니다.',
          'Classify alerts and prune the stale ones.',
        ),
        steps: [
          HubBotMissionStep(
            index: 0,
            title: _t('알림 수집', 'Collect alerts'),
            status: 'done',
          ),
          HubBotMissionStep(
            index: 1,
            title: _t('중요도 분류', 'Classify by importance'),
            status: 'pending',
          ),
          HubBotMissionStep(
            index: 2,
            title: _t('정리 결과 보고', 'Report the cleanup'),
            status: 'pending',
          ),
        ],
        createdAt: now,
        updatedAt: now,
      ),
    );
    final nowMs = DateTime.now().toUtc().millisecondsSinceEpoch;
    _hubBotJobs.addAll([
      HubBotJob(
        id: _nextJobId++,
        kind: 'background',
        status: 'running',
        title: _t('주간 배포 체크리스트 정리', 'Compile weekly release checklist'),
        prompt: _t(
          '이번 주 변경 사항과 테스트 결과를 취합해 배포 체크리스트를 작성해 줘.',
          'Gather this week’s changes and test results into a release checklist.',
        ),
        roomId: 'direct:hubbot',
        batchId: 'batch-demo-1',
        progressDetail: _t(
          'PR 4건의 변경 내역을 분석하고 있습니다…',
          'Analyzing diffs across 4 pull requests…',
        ),
        steeringNotes: List<String>.unmodifiable([
          _t('보안 체크 항목을 맨 위에 올려 줘.', 'Put security checks at the top.'),
        ]),
        createdAt: nowMs - 180000,
        startedAt: nowMs - 150000,
      ),
      HubBotJob(
        id: _nextJobId++,
        kind: 'detached_turn',
        status: 'completed',
        title: _t('봇 응답 지연 원인 요약', 'Summarize bot latency spikes'),
        prompt: _t(
          '최근 24시간 봇 지연 로그를 요약해 줘.',
          'Summarize bot latency logs from the last 24 hours.',
        ),
        roomId: 'direct:hubbot',
        resultSummary: _t(
          '평균 응답 1.2초로 정상이며, 어제 22시 일시적 타임아웃 1건만 확인되었습니다.',
          'Average latency is healthy at 1.2s; only 1 transient timeout occurred yesterday at 22:00.',
        ),
        createdAt: nowMs - 3600000,
        startedAt: nowMs - 3595000,
        finishedAt: nowMs - 3540000,
      ),
    ]);

    _peers.addAll([
      PeerInfo(
        id: 'me',
        alias: 'Operator',
        displayName: 'Operator',
        role: 'human',
        kind: 'peer',
        status: 'online',
        summary: _t('모바일 운영자', 'Mobile operator'),
        lastSeen: now,
      ),
      PeerInfo(
        id: 'scout',
        alias: 'Scout',
        displayName: 'Scout',
        role: 'claude',
        kind: 'mcp',
        status: 'online',
        activity: 'idle',
        summary: _t(
          '리서치·코드 분석 및 일정 요약 에이전트',
          'Research, code analysis & sprint summary agent',
        ),
        lastSeen: now,
        clientVersion: kAppVersion,
        clientAdapter: 'peers_client.py',
        voiceId: 'nova',
        voiceLabel: _t('노바 (선명한 여성)', 'Nova (Clear Female)'),
        voiceProvider: 'device',
        effectiveVoiceId: 'nova',
        effectiveVoiceLabel: _t('노바 (선명한 여성)', 'Nova (Clear Female)'),
        effectiveVoiceProvider: 'device',
      ),
      PeerInfo(
        id: 'builder',
        alias: 'Builder',
        displayName: 'Builder',
        role: 'codex',
        kind: 'mcp',
        status: 'online',
        activity: 'idle',
        summary: _t(
          '기능 구현·테스트 자동화 및 빌드 에이전트',
          'Feature implementation, test automation & build agent',
        ),
        lastSeen: now,
        clientVersion: kAppVersion,
        clientAdapter: 'peers_client.py',
        voiceId: 'echo',
        voiceLabel: _t('에코 (차분한 남성)', 'Echo (Calm Male)'),
        voiceProvider: 'device',
        effectiveVoiceId: 'echo',
        effectiveVoiceLabel: _t('에코 (차분한 남성)', 'Echo (Calm Male)'),
        effectiveVoiceProvider: 'device',
      ),
      PeerInfo(
        id: 'reviewer',
        alias: 'Reviewer',
        displayName: 'Reviewer',
        role: 'mcp',
        kind: 'service',
        status: 'offline',
        activity: 'idle',
        summary: _t(
          'PR 코드 리뷰·보안 점검 에이전트 (오프라인 대기)',
          'PR code review & security audit agent (offline standby)',
        ),
        lastSeen: _isoOffset(const Duration(minutes: -42)),
        clientVersion: kAppVersion,
        clientAdapter: 'peers_client.py',
        hasWakeHook: true,
      ),
    ]);

    _rooms.add(
      ChatRoomInfo(
        id: 'grp:launch',
        name: 'Launch Crew',
        members: const ['scout', 'builder', 'reviewer'],
        updatedAt: _isoOffset(const Duration(minutes: -4)),
        botRelay: true,
      ),
    );

    const sampleAttachment = MessageAttachment(
      id: 'demo_att_checklist',
      name: 'release-checklist.md',
      size: 1842,
      mime: 'text/markdown',
      sha256: 'demo-sha256-release-checklist',
    );
    _attachmentsById[sampleAttachment.id] = sampleAttachment;

    // 1) Offline reviewer message (older)
    _addSeedMessage(
      fromId: 'reviewer',
      toId: 'me',
      roomId: 'direct:reviewer',
      text: _t(
        '직전 릴리스 보안 점검과 정적 분석을 마쳤습니다. 현재는 오프라인 대기 중이며, 봇 탭에서 깨우거나 메시지를 남겨 두면 재연결 시 바로 처리합니다.',
        'Completed the previous release security check and static analysis. I am currently offline on standby — wake me from the Bots tab or leave a message for when I reconnect.',
      ),
      sentAt: _isoOffset(const Duration(minutes: -45)),
      delivered: true,
    );

    // 2) All-bots room broadcast
    _addSeedMessage(
      fromId: 'scout',
      toId: 'me',
      roomId: 'all',
      text: _t(
        '📣 데모 허브 준비 완료! 온라인 에이전트(Scout, Builder)가 대기 중입니다. 전체 대화방에서 `@Scout` 또는 `@Builder`로 지목하거나 모든 봇에게 한 번에 물어보세요.',
        '📣 Demo Hub is ready! Online agents (Scout, Builder) are standing by. Mention `@Scout` or `@Builder` here, or broadcast to all online bots at once.',
      ),
      sentAt: _isoOffset(const Duration(minutes: -20)),
      delivered: true,
    );

    // 3) 1:1 direct:builder with sample text attachment card
    _addSeedMessage(
      fromId: 'me',
      toId: 'builder',
      roomId: 'direct:builder',
      text: _t(
        '이번 오픈소스 릴리스 체크리스트와 테스트 결과 공유해 줄래?',
        'Can you share the open-source release checklist and test results?',
      ),
      sentAt: _isoOffset(const Duration(minutes: -14)),
      delivered: true,
    );
    _addSeedMessage(
      fromId: 'builder',
      toId: 'me',
      roomId: 'direct:builder',
      text: _t(
        '단위 테스트와 정적 분석 모두 통과했습니다. 아래 체크리스트 문서를 첨부해 두었어요.',
        'All unit tests and static analysis checks passed. I attached the release checklist below.',
      ),
      sentAt: _isoOffset(const Duration(minutes: -12)),
      delivered: true,
      attachments: const [sampleAttachment],
    );

    // 4) Group room grp:launch collaboration
    final launchAskTime = _isoOffset(const Duration(minutes: -8));
    final launchAskText = _t(
      '출시 전 최종 점검 현황 공유해 주세요!',
      'Please share the final pre-launch readiness update!',
    );
    _addSeedMessage(
      fromId: 'me',
      toId: 'scout',
      roomId: 'grp:launch',
      text: launchAskText,
      sentAt: launchAskTime,
      delivered: true,
    );
    _addSeedMessage(
      fromId: 'me',
      toId: 'builder',
      roomId: 'grp:launch',
      text: launchAskText,
      sentAt: launchAskTime,
      delivered: true,
    );
    final launchScoutMessage = _addSeedMessage(
      fromId: 'scout',
      toId: 'me',
      roomId: 'grp:launch',
      text: _t(
        '릴리스 노트 초안과 스토어 스크린샷 문구 정리를 완료했습니다. 업무 보드의 확인필요(Review) 카드에서 바로 검토하실 수 있어요.',
        'Drafted the release notes and store listing copy. You can review them right away on the Task Board under Review.',
      ),
      sentAt: _isoOffset(const Duration(minutes: -6)),
      delivered: true,
    );
    final builderStatusMessage = _addSeedMessage(
      fromId: 'builder',
      toId: 'me',
      roomId: 'grp:launch',
      text: _t(
        '빌드 파이프라인과 회귀 테스트가 모두 녹색(100% 통과)입니다. 추가 수정 사항이 있으면 바로 말씀해 주세요.',
        'The build pipeline and regression suite are all green (100% passing). Let me know if you need any last-minute tweaks.',
      ),
      sentAt: _isoOffset(const Duration(minutes: -4)),
      delivered: true,
    );

    final approvalId = _nextApprovalId++;
    final approvalCreatedAt = _isoOffset(const Duration(minutes: -3));
    _addSeedMessage(
      fromId: 'scout',
      toId: 'me',
      roomId: 'grp:launch',
      text: _t(
        '[승인요청 #$approvalId] 릴리스 태그 생성 승인\nLaunch Crew 협업 결과를 바탕으로 Scout가 v$kAppVersion 태그 생성을 요청했습니다.',
        '[Approval Request #$approvalId] Approve release tag creation\nScout requested creation of the v$kAppVersion tag from the Launch Crew collaboration.',
      ),
      sentAt: approvalCreatedAt,
      delivered: true,
    );
    _addSeedMessage(
      fromId: 'scout',
      toId: 'me',
      roomId: 'direct:scout',
      text: _t(
        '[승인요청 #$approvalId] 릴리스 태그 생성 승인\nLaunch Crew 협업 결과를 바탕으로 Scout가 v$kAppVersion 태그 생성을 요청했습니다.',
        '[Approval Request #$approvalId] Approve release tag creation\nScout requested creation of the v$kAppVersion tag from the Launch Crew collaboration.',
      ),
      sentAt: approvalCreatedAt,
      delivered: true,
    );
    _approvals.add(
      HumanApproval(
        id: approvalId,
        requesterId: 'scout',
        requesterAlias: 'Scout',
        targetHumanId: 'me',
        sourceRoomId: 'grp:launch',
        sourceRoomLabel: 'Launch Crew',
        sourceMessageId: launchScoutMessage.id,
        title: _t('릴리스 태그 생성 승인', 'Approve release tag creation'),
        summary: _t(
          'Scout가 정리한 릴리스 노트와 체크리스트를 바탕으로 v$kAppVersion 태그를 만들지 확인해 주세요.',
          'Confirm whether Scout may create the v$kAppVersion tag using the prepared release notes and checklist.',
        ),
        status: 'pending',
        createdAt: approvalCreatedAt,
      ),
    );

    if (includeChoiceApproval) {
      _seedChoiceApprovals(sourceMessageId: builderStatusMessage.id);
    }

    // 5) 1:1 direct:scout welcome message with quick-reply choice buttons
    _addSeedMessage(
      fromId: 'scout',
      toId: 'me',
      roomId: 'direct:scout',
      text: _t(
        '안녕하세요! **peers-bridge 데모 허브**에 오신 것을 환영합니다. 👋\n'
            '서버 설정 없이 1:1 채팅, 그룹 협업방, 업무 보드, 파일 첨부, 빠른 선택지를 지금 바로 체험해 보세요.\n\n'
            '[선택지]\n'
            '- 프로젝트 상태 요약\n'
            '- 오늘 할 일 보기\n'
            '- 기능 안내',
        'Welcome to the **peers-bridge Demo Hub**! 👋\n'
            'Try 1:1 chats, group rooms, the task board, file attachments, and quick-reply choices right away — no server setup needed.\n\n'
            '[choices]\n'
            '- Project status summary\n'
            '- Show today\'s tasks\n'
            '- Feature guide',
      ),
      sentAt: _isoOffset(const Duration(minutes: -2)),
      delivered: false,
    );

    // Seed Task Board items across queued, in_progress, review, done
    _tasks.addAll([
      TaskItem(
        id: _nextTaskId++,
        title: _t('다국어 온보딩 카피 다듬기', 'Polish multilingual onboarding copy'),
        description: _t(
          '첫 실행 화면의 한국어/영어 안내 문구와 데모 진입 버튼을 점검합니다.',
          'Review Korean/English welcome strings and the one-tap demo entry copy.',
        ),
        status: 'queued',
        priority: 'low',
        assignees: const ['scout'],
        roomId: 'direct:scout',
        latestUpdate: _t('대기열에 등록됨', 'Added to backlog queue'),
        createdAt: _isoOffset(const Duration(hours: -3)),
        updatedAt: _isoOffset(const Duration(hours: -2)),
        updates: [
          TaskUpdateEntry(
            at: _isoOffset(const Duration(hours: -3)),
            by: 'Operator',
            kind: 'created',
            text: _t('업무 생성됨', 'Task created'),
          ),
        ],
      ),
      TaskItem(
        id: _nextTaskId++,
        title: _t('오프라인 봇 재연결 알림 테스트', 'Verify offline bot reconnect alerts'),
        description: _t(
          '오프라인 상태인 Reviewer 봇에게 보낸 메시지가 재연결 시 누락 없이 전달되는지 확인합니다.',
          'Confirm messages queued for an offline bot deliver cleanly upon reconnect.',
        ),
        status: 'in_progress',
        priority: 'high',
        assignees: const ['builder'],
        responded: const ['builder'],
        roomId: 'direct:builder',
        latestUpdate: _t(
          'Builder가 재전송 큐 시나리오 테스트 실행 중',
          'Builder is running delivery queue tests',
        ),
        createdAt: _isoOffset(const Duration(hours: -2)),
        updatedAt: _isoOffset(const Duration(minutes: -18)),
        dueAt: _isoOffset(const Duration(minutes: -10)),
        updates: [
          TaskUpdateEntry(
            at: _isoOffset(const Duration(minutes: -18)),
            by: 'Builder',
            kind: 'progress',
            text: _t(
              '재전송 큐 시나리오 4/5 통과',
              'Delivery queue scenarios 4/5 passing',
            ),
          ),
        ],
      ),
      TaskItem(
        id: _nextTaskId++,
        title: _t(
          'v$kAppVersion 릴리스 노트 및 체크리스트 검토',
          'Review v$kAppVersion release notes & checklist',
        ),
        description: _t(
          'Launch Crew가 정리한 릴리스 노트와 스토어 심사 안내 문구를 최종 확인합니다.',
          'Final review of the release notes and store review guide drafted by Launch Crew.',
        ),
        status: 'review',
        priority: 'high',
        assignees: const ['scout', 'builder'],
        responded: const ['scout', 'builder'],
        roomId: 'grp:launch',
        latestUpdate: _t(
          'Scout가 초안 작성을 마쳐 확인을 기다리고 있습니다.',
          'Scout finished the draft and requested your review.',
        ),
        createdAt: _isoOffset(const Duration(hours: -4)),
        updatedAt: _isoOffset(const Duration(minutes: -6)),
        updates: [
          TaskUpdateEntry(
            at: _isoOffset(const Duration(minutes: -6)),
            by: 'Scout',
            kind: 'review',
            text: _t('초안 및 체크리스트 첨부 완료', 'Draft and checklist attached'),
          ),
        ],
      ),
      TaskItem(
        id: _nextTaskId++,
        title: _t(
          'CI 정적 분석 및 단위 테스트 통과',
          'Pass CI static analysis & unit tests',
        ),
        description: _t(
          '모바일 클라이언트 전체 분석기와 핵심 테스트 스위트 검증을 완료했습니다.',
          'Completed full analyzer and core unit test suite verification.',
        ),
        status: 'done',
        priority: 'normal',
        assignees: const ['builder', 'reviewer'],
        responded: const ['builder', 'reviewer'],
        roomId: 'grp:launch',
        latestUpdate: _t('모든 검사 항목 통과 완료', 'All checks passed'),
        createdAt: _isoOffset(const Duration(hours: -5)),
        updatedAt: _isoOffset(const Duration(minutes: -30)),
        updates: [
          TaskUpdateEntry(
            at: _isoOffset(const Duration(minutes: -30)),
            by: 'Reviewer',
            kind: 'done',
            text: _t('정적 분석·보안 체크 이상 없음', 'Analyzer and security checks clean'),
          ),
        ],
      ),
    ]);

    _seedInitialBotSchedules();
  }

  void _seedInitialBotSchedules() {
    final now = DateTime.now();
    final todayBase = DateTime(now.year, now.month, now.day, 10, 0);
    String isoAt(DateTime dt) => dt.toUtc().toIso8601String();

    final t1Start = todayBase;
    final t1End = t1Start.add(const Duration(minutes: 60));
    final t2Start = todayBase.add(const Duration(minutes: 30));
    final t2End = t2Start.add(const Duration(minutes: 60));
    final t3Start = todayBase.add(const Duration(hours: 3));
    final t3End = t3Start.add(const Duration(minutes: 90));
    final t4Start = todayBase.add(const Duration(hours: 5));
    final t4End = t4Start.add(const Duration(minutes: 60));
    final t5OldStart = todayBase.add(const Duration(hours: 2));
    final t5Start = todayBase.add(const Duration(days: 1, hours: 1));
    final t5End = t5Start.add(const Duration(minutes: 60));

    _botSchedules.addAll(<BotScheduleItem>[
      BotScheduleItem(
        id: _nextScheduleId++,
        botId: 'scout',
        botName: 'Scout',
        botStatus: 'online',
        botActivity: 'idle',
        theme: _t('Shipmas 해커톤', 'Shipmas Hackathon'),
        title: _t('API Key 수령 및 환경 점검', 'Collect API keys & verify env'),
        why: _t(
          '오후 통합 테스트 전 파트너 API 키와 쿼터를 확정해야 빌더가 막히지 않음',
          'Confirm partner API keys and quotas before afternoon integration tests',
        ),
        details: _t(
          '키 발급 후 테스트 엔드포인트 200 응답까지 확인합니다.',
          'Verify a 200 response from the staging endpoint after key issuance.',
        ),
        scheduledAt: isoAt(t1Start),
        endAt: isoAt(t1End),
        durationMin: 60,
        status: 'pending',
        source: 'hubbot',
        createdBy: 'hubbot',
        updatedBy: 'hubbot',
        createdAt: _isoOffset(const Duration(hours: -3)),
        updatedAt: _isoOffset(const Duration(minutes: -20)),
      ),
      BotScheduleItem(
        id: _nextScheduleId++,
        botId: 'scout',
        botName: 'Scout',
        botStatus: 'online',
        botActivity: 'idle',
        theme: _t('Shipmas 해커톤', 'Shipmas Hackathon'),
        title: _t('경쟁사 데모 영상 요약', 'Summarize competitor demo videos'),
        why: _t(
          '발표 차별화 포인트를 잡기 위해 핵심 플로우 3가지를 비교 정리',
          'Compare three core user flows to sharpen our pitch differentiation',
        ),
        scheduledAt: isoAt(t2Start),
        endAt: isoAt(t2End),
        durationMin: 60,
        status: 'hold',
        source: 'hubbot',
        createdBy: 'hubbot',
        updatedBy: 'hubbot',
        createdAt: _isoOffset(const Duration(hours: -2)),
        updatedAt: _isoOffset(const Duration(minutes: -15)),
      ),
      BotScheduleItem(
        id: _nextScheduleId++,
        botId: 'builder',
        botName: 'Builder',
        botStatus: 'online',
        botActivity: 'working',
        theme: _t('v$kAppVersion 릴리스', 'v$kAppVersion Release'),
        title: _t('재전송 큐 통합 테스트 실행', 'Run delivery queue integration tests'),
        why: _t(
          '오프라인 복구 시 메시지 유실이 없는지 배포 전 회귀 검증 필수',
          'Verify zero message loss during offline recovery before release',
        ),
        details: _t(
          '시나리오 5건 전체 통과 후 결과 로그를 현황판에 첨부합니다.',
          'Attach the full 5-scenario test report to the board after completion.',
        ),
        scheduledAt: isoAt(t3Start),
        endAt: isoAt(t3End),
        durationMin: 90,
        status: 'pending',
        taskId: 1,
        roomId: 'direct:builder',
        source: 'hubbot',
        createdBy: 'hubbot',
        updatedBy: 'hubbot',
        createdAt: _isoOffset(const Duration(hours: -2)),
        updatedAt: _isoOffset(const Duration(minutes: -10)),
        lastWakeupAt: _isoOffset(const Duration(minutes: -12)),
        wakeupCount: 1,
      ),
      BotScheduleItem(
        id: _nextScheduleId++,
        botId: 'reviewer',
        botName: 'Reviewer',
        botStatus: 'online',
        botActivity: 'idle',
        theme: _t('품질 게이트', 'Quality Gate'),
        title: _t(
          '정적 분석 및 보안 체크 마감',
          'Finish static analysis & security audit',
        ),
        why: _t(
          '스토어 제출 전 경고 0건과 권한 누락 여부를 최종 보증',
          'Guarantee zero analyzer warnings and clean permissions before submission',
        ),
        scheduledAt: isoAt(t4Start),
        endAt: isoAt(t4End),
        durationMin: 60,
        status: 'done',
        source: 'hubbot',
        createdBy: 'hubbot',
        updatedBy: 'reviewer',
        createdAt: _isoOffset(const Duration(hours: -5)),
        updatedAt: _isoOffset(const Duration(minutes: -25)),
      ),
      BotScheduleItem(
        id: _nextScheduleId++,
        botId: 'builder',
        botName: 'Builder',
        botStatus: 'online',
        botActivity: 'working',
        theme: _t('v$kAppVersion 릴리스', 'v$kAppVersion Release'),
        title: _t('스토어 스크린샷 다크모드 캡처', 'Capture dark-mode store screenshots'),
        why: _t(
          '최종 UI 패치 머지 이후에 캡처해야 재작업을 피할 수 있음',
          'Wait until the final UI polish merges to avoid re-shooting screenshots',
        ),
        scheduledAt: isoAt(t5Start),
        endAt: isoAt(t5End),
        durationMin: 60,
        status: 'deferred',
        deferredFrom: isoAt(t5OldStart),
        deferReason: _t(
          '다크 테마 대비 조정 PR 머지 대기',
          'Waiting for dark-theme contrast PR merge',
        ),
        source: 'human',
        createdBy: 'human',
        updatedBy: 'human',
        createdAt: _isoOffset(const Duration(hours: -4)),
        updatedAt: _isoOffset(const Duration(minutes: -5)),
      ),
    ]);
  }

  BotSchedulesSummary _computeBotSchedulesSummary() {
    var pending = 0;
    var done = 0;
    var hold = 0;
    var deferred = 0;
    String? latestUpdated;
    for (final s in _botSchedules) {
      switch (s.status) {
        case 'done':
          done++;
        case 'hold':
          hold++;
        case 'deferred':
          deferred++;
        default:
          pending++;
      }
      if (s.updatedAt.isNotEmpty &&
          (latestUpdated == null || s.updatedAt.compareTo(latestUpdated) > 0)) {
        latestUpdated = s.updatedAt;
      }
    }
    return BotSchedulesSummary(
      total: _botSchedules.length,
      pending: pending,
      done: done,
      hold: hold,
      deferred: deferred,
      updatedAt: latestUpdated,
    );
  }

  /// Seeds the multi-choice and cancelled approval fixtures used when
  /// [includeChoiceApproval] is enabled.
  ///
  /// (a) A pending 3-way (3-choice) approval relayed into `direct:builder`
  ///     so the mobile card can render full-width option buttons.
  /// (b) An already-cancelled approval in `direct:reviewer` so the cancelled
  ///     status chip (cancelled) can be exercised without a live decision.
  void _seedChoiceApprovals({required int sourceMessageId}) {
    final choiceId = _nextApprovalId++;
    final choiceCreatedAt = _isoOffset(const Duration(minutes: -2));
    _addSeedMessage(
      fromId: 'builder',
      toId: 'me',
      roomId: 'direct:builder',
      text: _t(
        '[승인요청 #$choiceId] Archil 제출용 YouTube 채널 선택 (삼지선다)\n'
            'Archil이 이번 달 제출할 YouTube 채널을 3가지 후보 중에서 골라 주세요.',
        '[Approval Request #$choiceId] Choose the YouTube channel for Archil\'s submission (3-way choice)\nPick one of the three candidate channels for this month.',
      ),
      sentAt: choiceCreatedAt,
      delivered: true,
    );
    _approvals.add(
      HumanApproval(
        id: choiceId,
        requesterId: 'builder',
        requesterAlias: 'Builder',
        targetHumanId: 'me',
        sourceRoomId: 'grp:launch',
        sourceRoomLabel: 'Launch Crew',
        sourceMessageId: sourceMessageId,
        title: _t(
          'Archil 제출용 YouTube 채널 선택 (삼지선다)',
          'Choose the YouTube channel for Archil (3-way)',
        ),
        summary: _t(
          'Archil이 최종 제출할 YouTube 채널을 3가지 후보 중에서 선택해 주세요. 선택한 채널로 제출이 진행됩니다.',
          'Pick one of the three candidate channels Archil should submit to. The submission proceeds on the chosen channel.',
        ),
        options: [
          _t('인플로(추천)', 'Inflow (recommended)'),
          _t(
            '월간 코드리뷰 — 국내외 기술 아티클을 월간 단위로 큐레이션해서 요약 뉴스레터로 제공하는 채널',
            'Monthly Code Review — a curated monthly digest channel that summarizes Korean and international engineering articles',
          ),
          _t('테크 브리핑', 'Tech Briefing'),
        ],
        status: 'pending',
        createdAt: choiceCreatedAt,
      ),
    );

    final cancelledId = _nextApprovalId++;
    final cancelledCreatedAt = _isoOffset(const Duration(minutes: -90));
    _addSeedMessage(
      fromId: 'reviewer',
      toId: 'me',
      roomId: 'direct:reviewer',
      text: _t(
        '[승인요청 #$cancelledId] 야간 점검 창구 승인\n제출 마감이 지나 자동으로 취소된 승인 요청입니다.',
        '[Approval Request #$cancelledId] Nightly maintenance window approval\nThis approval request was cancelled automatically after the submission deadline.',
      ),
      sentAt: cancelledCreatedAt,
      delivered: true,
    );
    _approvals.add(
      HumanApproval(
        id: cancelledId,
        requesterId: 'reviewer',
        requesterAlias: 'Reviewer',
        targetHumanId: 'me',
        sourceRoomId: 'grp:launch',
        sourceRoomLabel: 'Launch Crew',
        sourceMessageId: sourceMessageId,
        title: _t('야간 점검 창구 승인', 'Nightly maintenance window approval'),
        summary: _t(
          '정기 야간 점검 창구 진행 여부를 확인하는 승인 요청이었습니다. 마감 후 자동 취소되었습니다.',
          'An approval asking whether to run the scheduled nightly maintenance window. It was cancelled automatically after the deadline.',
        ),
        status: 'cancelled',
        decisionNote: _t(
          '제출 마감 후 자동 취소됨',
          'Cancelled automatically after the submission deadline',
        ),
        decidedBy: 'hub',
        createdAt: cancelledCreatedAt,
        decidedAt: _isoOffset(const Duration(minutes: -80)),
      ),
    );
  }

  ChatMessage _addSeedMessage({
    required String fromId,
    required String toId,
    required String roomId,
    required String text,
    required String sentAt,
    required bool delivered,
    List<MessageAttachment> attachments = const [],
  }) {
    final fromPeer = _peerById(fromId);
    final toPeer = _peerById(toId);
    final msg = ChatMessage(
      id: _nextMessageId++,
      fromId: fromId,
      toId: toId,
      fromAlias: fromPeer?.alias ?? fromId,
      fromDisplayName: fromPeer?.displayName ?? fromPeer?.alias ?? fromId,
      toAlias: toPeer?.alias ?? toId,
      text: text,
      sentAt: sentAt,
      delivered: delivered,
      deliveredAt: delivered ? sentAt : null,
      roomId: roomId,
      attachments: attachments,
    );
    _messages.add(msg);
    return msg;
  }
}
