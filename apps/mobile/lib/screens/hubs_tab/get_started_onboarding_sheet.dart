part of '../hubs_tab.dart';

class GetStartedBotTemplate {
  const GetStartedBotTemplate({
    required this.id,
    required this.category,
    required this.role,
    required this.titleKo,
    required this.titleEn,
    required this.descKo,
    required this.descEn,
    required this.transportKo,
    required this.transportEn,
    required this.icon,
    required this.matchTokens,
  });

  final String id;
  final String category; // 'pc' | 'cloud' | 'appbot'
  final String role;
  final String titleKo;
  final String titleEn;
  final String descKo;
  final String descEn;
  final String transportKo;
  final String transportEn;
  final IconData icon;
  final List<String> matchTokens;

  bool matchesPeer(PeerInfo peer) {
    final hay = [
      peer.id,
      peer.alias ?? '',
      peer.displayName ?? '',
      peer.agentName ?? '',
      peer.role ?? '',
      peer.kind ?? '',
      peer.clientAdapter ?? '',
      peer.serviceProvider ?? '',
    ].join(' ').toLowerCase();
    for (final tok in matchTokens) {
      if (hay.contains(tok)) return true;
    }
    return false;
  }
}

const List<GetStartedBotTemplate> kGetStartedBotTemplates = [
  GetStartedBotTemplate(
    id: 'openbot',
    category: 'pc',
    role: 'openbot',
    titleKo: 'OpenBot',
    titleEn: 'OpenBot',
    descKo: 'PC·서버에서 상시 실행되는 멀티 에이전트 브릿지',
    descEn: 'Always-on multi-agent PC/server bridge daemon',
    transportKo: 'CLI 데몬 (SSE)',
    transportEn: 'CLI Daemon (SSE)',
    icon: Icons.memory_rounded,
    matchTokens: ['openbot'],
  ),
  GetStartedBotTemplate(
    id: 'grokbot',
    category: 'cloud',
    role: 'grokbot',
    titleKo: 'GrokBot',
    titleEn: 'GrokBot',
    descKo: '클라우드 리서치·실시간 트렌드 브리핑 봇',
    descEn: 'Cloud research & live trend briefing bot',
    transportKo: 'custom.peers-bridge',
    transportEn: 'custom.peers-bridge',
    icon: Icons.travel_explore_rounded,
    matchTokens: ['grokbot', 'grok', '그록'],
  ),
  GetStartedBotTemplate(
    id: 'claude',
    category: 'pc',
    role: 'claude',
    titleKo: 'Claude Code',
    titleEn: 'Claude Code',
    descKo: '로컬 코드베이스 구현·리뷰 코딩 에이전트',
    descEn: 'Local codebase implementation & review agent',
    transportKo: 'CLI 데몬 / MCP',
    transportEn: 'CLI Daemon / MCP',
    icon: Icons.terminal_rounded,
    matchTokens: ['claude'],
  ),
  GetStartedBotTemplate(
    id: 'codex',
    category: 'pc',
    role: 'codex',
    titleKo: 'Codex',
    titleEn: 'Codex',
    descKo: '자동 테스트·리팩터링·PR 검증 코딩 CLI 봇',
    descEn: 'Automated testing, refactoring & PR verification CLI bot',
    transportKo: 'CLI 데몬 (SSE)',
    transportEn: 'CLI Daemon (SSE)',
    icon: Icons.code_rounded,
    matchTokens: ['codex'],
  ),
  GetStartedBotTemplate(
    id: 'muse',
    category: 'cloud',
    role: 'muse',
    titleKo: 'Muse',
    titleEn: 'Muse',
    descKo: '4요소 30초 폴링 워처 + 15초 훅 기반 클라우드 전담 에이전트',
    descEn: 'Managed cloud agent via 4-element 30s polling watcher + 15s hook',
    transportKo: 'surrogate 훅 (평문토큰 0)',
    transportEn: 'Surrogate Hook (0 token files)',
    icon: Icons.cloud_done_outlined,
    matchTokens: ['muse', '뮤즈'],
  ),
  GetStartedBotTemplate(
    id: 'appbot',
    category: 'appbot',
    role: 'pickle',
    titleKo: '피클·부이 앱봇',
    titleEn: 'Pickle · Bui AppBot',
    descKo: '모바일 AI 앱에서 Vault 인증 + 5분/15분 루틴 연결',
    descEn: 'Mobile AI app with Vault auth + 5m/15m routine',
    transportKo: 'HTTP + Vault',
    transportEn: 'HTTP + Vault',
    icon: Icons.smartphone_rounded,
    matchTokens: ['pickle', '피클', 'bui', '부이', 'appbot'],
  ),
];

/// Opens the Hippo AI 'Get Started' Onboarding Sheet (`isScrollControlled: true`).
Future<void> showGetStartedOnboardingSheet(
  BuildContext context,
  HubController controller, {
  ValueChanged<int>? onOpenTab,
  VoidCallback? onDismissed,
}) {
  return showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    builder: (_) => _GetStartedOnboardingSheet(
      controller: controller,
      onOpenTab: onOpenTab,
      onDismissed: onDismissed,
    ),
  );
}

class _GetStartedOnboardingSheet extends StatefulWidget {
  const _GetStartedOnboardingSheet({
    required this.controller,
    this.onOpenTab,
    this.onDismissed,
  });

  final HubController controller;
  final ValueChanged<int>? onOpenTab;
  final VoidCallback? onDismissed;

  @override
  State<_GetStartedOnboardingSheet> createState() =>
      _GetStartedOnboardingSheetState();
}

class _GetStartedOnboardingSheetState
    extends State<_GetStartedOnboardingSheet> {
  final GlobalKey _templatesSectionKey = GlobalKey();
  String _selectedCategory = 'all';
  String? _selectedTemplateId;
  String? _copiedTemplateId;
  Timer? _copyFeedbackTimer;

  Future<void> _skipSetup() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setBool(kOnboardingDismissedPrefKey, true);
    } catch (_) {}
    widget.onDismissed?.call();
    if (mounted) {
      Navigator.of(context).pop();
    }
  }

  /// Scrolls the sheet to the bot template picker.
  void _showTemplates() {
    final target = _templatesSectionKey.currentContext;
    if (target != null) {
      Scrollable.ensureVisible(target, alignment: 0.1);
    }
  }

  /// Tapping a card selects and expands it; tapping the already-selected
  /// card collapses it again. Selection feedback stays inline in the sheet
  /// (the expanded detail container) instead of a SnackBar that renders
  /// behind the modal bottom sheet.
  void _applyTemplate(GetStartedBotTemplate tpl) {
    setState(() {
      _selectedTemplateId = _selectedTemplateId == tpl.id ? null : tpl.id;
    });
  }

  /// Copies the template connection snippet and shows inline "copied"
  /// feedback on the copy button for 2 seconds.
  void _copyTemplateSnippet(String templateId, String snippet) {
    Clipboard.setData(ClipboardData(text: snippet));
    setState(() => _copiedTemplateId = templateId);
    _copyFeedbackTimer?.cancel();
    _copyFeedbackTimer = Timer(const Duration(seconds: 2), () {
      if (mounted) {
        setState(() => _copiedTemplateId = null);
      }
    });
  }

  /// Closes the onboarding sheet and switches to the Chats tab (index 0).
  void _openChatFromTemplate() {
    Navigator.of(context).pop();
    widget.onOpenTab?.call(0);
  }

  /// Concise per-template connection steps shown in the expanded detail
  /// container. Unknown template ids fall back to generic SSE steps.
  List<String> _templateSetupSteps(AppStrings s, GetStartedBotTemplate tpl) {
    switch (tpl.id) {
      case 'openbot':
        return [
          s.t('1. 터미널에서 openbot을 설치합니다.', '1. Install openbot in a terminal.'),
          s.t('2. 아래 허브 주소를 설정에 넣습니다.', '2. Put the hub URL below into its config.'),
          s.t('3. 데몬을 시작하면 SSE로 자동 연결됩니다.', '3. Start the daemon and it connects via SSE.'),
        ];
      case 'grokbot':
        return [
          s.t('1. 클라우드에 grokbot 서비스를 배포합니다.', '1. Deploy the grokbot service in the cloud.'),
          s.t('2. 허브 주소를 환경변수로 지정합니다.', '2. Set the hub URL as an environment variable.'),
          s.t('3. 배포 후 브리핑 루틴이 자동 시작됩니다.', '3. Briefing routines start automatically after deploy.'),
        ];
      case 'claude':
        return [
          s.t('1. PC에 Claude Code CLI를 설치합니다.', '1. Install the Claude Code CLI on your PC.'),
          s.t('2. MCP/데몬 설정에 허브 주소를 넣습니다.', '2. Add the hub URL to the MCP/daemon config.'),
          s.t('3. 실행 후 이 대화방에서 지시를 주고받습니다.', '3. Run it and send instructions from this chat room.'),
        ];
      case 'codex':
        return [
          s.t('1. PC에 Codex CLI를 설치합니다.', '1. Install the Codex CLI on your PC.'),
          s.t('2. 데몬 설정에 허브 주소를 지정합니다.', '2. Set the hub URL in the daemon config.'),
          s.t('3. 테스트·PR 검증 작업을 대화방으로 요청합니다.', '3. Request testing and PR verification from the chat room.'),
        ];
      case 'muse':
        return [
          s.t('1. 클라우드에 Muse 워처를 등록합니다.', '1. Register the Muse watcher in the cloud.'),
          s.t('2. 허브 주소와 토큰을 등록합니다.', '2. Register the hub URL and token.'),
          s.t('3. 30초 폴링으로 업무를 자동 수행합니다.', '3. It handles work via 30-second polling.'),
        ];
      case 'appbot':
        return [
          s.t('1. 모바일 AI 앱에서 피클/부이를 엽니다.', '1. Open Pickle or Bui in a mobile AI app.'),
          s.t('2. Vault 인증에 허브 주소를 입력합니다.', '2. Enter the hub URL for Vault auth.'),
          s.t('3. 5분/15분 루틴이 자동 연결됩니다.', '3. 5m/15m routines connect automatically.'),
        ];
      default:
        return [
          s.t('1. 봇 클라이언트를 설치합니다.', '1. Install the bot client.'),
          s.t('2. 허브 주소를 설정에 넣고 실행합니다.', '2. Add the hub URL to its config and run it.'),
        ];
    }
  }

  @override
  void dispose() {
    _copyFeedbackTimer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: widget.controller,
      builder: (context, _) {
        final c = widget.controller;
        final s = AppStrings.of(context, c);
        final isDark = Theme.of(context).brightness == Brightness.dark;
        final mutedFg = isDark ? AppColors.darkSoft : AppColors.slateLightText;
        final emeraldFg = isDark ? AppColors.emerald : AppColors.emeraldLightText;
        final accentFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
        final borderCol = isDark ? AppColors.darkBorder : AppColors.lightBorder;
        final panelBg = isDark ? AppColors.darkCard : AppColors.lightBg;

        // Online pill colors (WCAG AA >= 4.5:1 in light & dark)
        final onlineFg = isDark ? AppColors.livePillText : const Color(0xFF065F46);
        final onlineBg = isDark ? AppColors.livePillBg : const Color(0xFFECFDF5);

        final totalMessages = c.messages.values.fold<int>(
          0,
          (acc, list) => acc + list.length,
        );
        final hasHub = c.activeHub != null &&
            c.connectionState == HubConnectionState.live;
        final hasOperator = c.mePeer != null;
        final hasBot = c.botPeers.isNotEmpty;
        final hasMessage = totalMessages > 0;
        final hasAlertsOrRooms =
            c.notificationsEnabled || c.quietHoursEnabled || c.rooms.isNotEmpty;

        final checklist = <({
          bool done,
          String title,
          String subtitle,
          String ctaLabel,
          VoidCallback onCta,
        })>[
          (
            done: hasHub,
            title: s.t('1. 허브 연결', '1. Connect Hub'),
            subtitle: hasHub
                ? '${c.activeHub!.name} · ${c.activeHub!.url}'
                : s.t(
                    '실시간 허브를 추가하거나 연결해 워크스페이스를 활성화하세요.',
                    'Connect a live hub to activate your workspace.',
                  ),
            ctaLabel: s.t('허브 연결', 'Connect Hub'),
            onCta: () {
              if (c.activeHub != null) {
                c.connectActiveHub();
              } else {
                Navigator.of(context).pop();
                Navigator.of(context).push(
                  MaterialPageRoute(
                    builder: (_) =>
                        OnboardingScreen(controller: c, isModal: true),
                  ),
                );
              }
            },
          ),
          (
            done: hasOperator,
            title: s.t('2. 운영자(나) 등록', '2. Register Operator'),
            subtitle: hasOperator
                ? s.t(
                    '등록됨: ${c.mePeer!.label} (${c.mePeer!.id})',
                    'Registered: ${c.mePeer!.label} (${c.mePeer!.id})',
                  )
                : s.t(
                    '1:1 및 그룹방 답장이 자연스럽게 이어지도록 나를 등록하세요.',
                    'Register yourself as human operator for clean replies.',
                  ),
            ctaLabel: s.t('나 등록', 'Register Me'),
            onCta: () => c.ensureHumanOperatorExists(),
          ),
          (
            done: hasBot,
            title: s.t('3. 첫 AI 봇 연결', '3. Connect First Bot'),
            subtitle: hasBot
                ? s.t(
                    '${c.botPeers.length}대 등록됨 (온라인 ${c.onlineBots.length})',
                    '${c.botPeers.length} registered (${c.onlineBots.length} online)',
                  )
                : s.t(
                    '아래 1클릭 템플릿으로 첫 봇을 연결하세요.',
                    'Connect your first bot with a 1-click template below.',
                  ),
            ctaLabel: s.t('템플릿 선택', 'Pick Template'),
            onCta: _showTemplates,
          ),
          (
            done: hasMessage,
            title: s.t('4. 첫 메시지 송수신', '4. Send First Message'),
            subtitle: hasMessage
                ? s.t(
                    '메시지 $totalMessages건 송수신 완료',
                    '$totalMessages message(s) exchanged',
                  )
                : s.t(
                    '대화방에서 봇에게 첫 인사를 보내 응답을 확인하세요.',
                    'Open Chats and say hello to verify bot round-trip.',
                  ),
            ctaLabel: s.t('대화방 이동', 'Open Chats'),
            onCta: () {
              Navigator.of(context).pop();
              widget.onOpenTab?.call(0);
            },
          ),
          (
            done: hasAlertsOrRooms,
            title: s.t('5. 알림 · 워크스페이스 준비', '5. Configure Alerts'),
            subtitle: hasAlertsOrRooms
                ? s.t(
                    '알림 또는 팀 대화방 설정이 활성화되었습니다.',
                    'Alerts or workspace rooms are configured.',
                  )
                : s.t(
                    '봇 답장 푸시 알림을 켜서 응답을 놓치지 마세요.',
                    'Enable push alerts so you never miss bot replies.',
                  ),
            ctaLabel: s.t('알림 켜기', 'Enable Alerts'),
            onCta: () => c.setNotificationsEnabled(true),
          ),
        ];

        final doneCount = checklist.where((step) => step.done).length;
        final activeStepIndex = checklist.indexWhere((step) => !step.done);
        final visibleTemplates = _selectedCategory == 'all'
            ? kGetStartedBotTemplates
            : kGetStartedBotTemplates
                  .where((t) => t.category == _selectedCategory)
                  .toList(growable: false);

        final maxSheetHeight = MediaQuery.of(context).size.height * 0.90;

        return AppSheetSafeArea(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 16),
          child: ConstrainedBox(
            constraints: BoxConstraints(maxHeight: maxSheetHeight),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Row(
                  children: [
                    Icon(
                      Icons.rocket_launch_rounded,
                      size: 20,
                      color: accentFg,
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Semantics(
                        header: true,
                        child: Text(
                          s.t('시작 가이드', 'Get Started'),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: 17,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ),
                    ),
                    Semantics(
                      button: true,
                      label: s.t('시작 가이드 닫기', 'Close Get Started'),
                      child: IconButton(
                        key: const ValueKey('get-started-close-btn'),
                        style: IconButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          visualDensity: VisualDensity.standard,
                          tapTargetSize: MaterialTapTargetSize.padded,
                        ),
                        tooltip: s.t('닫기', 'Close'),
                        icon: const Icon(Icons.close_rounded),
                        onPressed: () => Navigator.of(context).pop(),
                      ),
                    ),
                  ],
                ),
                const Divider(height: 1),
                Flexible(
                  child: SingleChildScrollView(
                    key: const ValueKey('get-started-sheet-scroll'),
                    padding: const EdgeInsets.only(top: 12, bottom: 12),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        // ── Section 1: 5-Step Live Checklist ──
                        Container(
                          key: const ValueKey('get-started-checklist-section'),
                          width: double.infinity,
                          padding: const EdgeInsets.all(14),
                          decoration: BoxDecoration(
                            color: panelBg,
                            borderRadius: BorderRadius.circular(AppRadius.md),
                            border: Border.all(color: borderCol),
                          ),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Wrap(
                                spacing: 8,
                                runSpacing: 6,
                                alignment: WrapAlignment.spaceBetween,
                                crossAxisAlignment: WrapCrossAlignment.center,
                                children: [
                                  Text(
                                    s.t(
                                      '워크스페이스 설정 ($doneCount / 5)',
                                      'Set up your workspace ($doneCount of 5)',
                                    ),
                                    key: const ValueKey(
                                      'get-started-progress-title',
                                    ),
                                    style: const TextStyle(
                                      fontSize: 14.5,
                                      fontWeight: FontWeight.w700,
                                      fontFeatures: [
                                        FontFeature.tabularFigures(),
                                      ],
                                    ),
                                  ),
                                  TextButton.icon(
                                    key: const ValueKey(
                                      'get-started-replay-tour-btn',
                                    ),
                                    style: TextButton.styleFrom(
                                      foregroundColor: accentFg,
                                      minimumSize: const Size(48, 48),
                                      visualDensity: VisualDensity.standard,
                                      tapTargetSize:
                                          MaterialTapTargetSize.padded,
                                    ),
                                    onPressed: () =>
                                        showOnboardingSpotlightTour(
                                          context,
                                          isKo: s.isKorean,
                                          force: true,
                                          onComplete: _showTemplates,
                                        ),
                                    icon: const Icon(
                                      Icons.tour_outlined,
                                      size: 16,
                                    ),
                                    label: Text(
                                      s.t('투어 다시 보기', 'Replay tour'),
                                    ),
                                  ),
                                  Semantics(
                                    button: true,
                                    label: s.t('설정 건너뛰기', 'Skip setup'),
                                    child: Tooltip(
                                      message: s.t(
                                        '온보딩 건너뛰기',
                                        'Skip onboarding setup',
                                      ),
                                      child: TextButton(
                                        key: const ValueKey(
                                          'get-started-skip-btn',
                                        ),
                                        style: TextButton.styleFrom(
                                          minimumSize: const Size(48, 48),
                                          visualDensity: VisualDensity.standard,
                                          tapTargetSize:
                                              MaterialTapTargetSize.padded,
                                        ),
                                        onPressed: _skipSetup,
                                        child: Text(
                                          s.t('설정 건너뛰기', 'Skip setup'),
                                        ),
                                      ),
                                    ),
                                  ),
                                ],
                              ),
                              const SizedBox(height: 6),
                              ClipRRect(
                                borderRadius: BorderRadius.circular(999),
                                child: LinearProgressIndicator(
                                  key: const ValueKey(
                                    'get-started-progress-bar',
                                  ),
                                  minHeight: 7,
                                  value: doneCount / 5.0,
                                  backgroundColor: borderCol.withValues(
                                    alpha: 0.65,
                                  ),
                                  valueColor: AlwaysStoppedAnimation<Color>(
                                    emeraldFg,
                                  ),
                                ),
                              ),
                              const SizedBox(height: 12),
                              for (var i = 0; i < checklist.length; i++) ...[
                                () {
                                  final item = checklist[i];
                                  final isActive = i == activeStepIndex;
                                  return Container(
                                    key: ValueKey('get-started-step-$i'),
                                    margin: EdgeInsets.only(
                                      bottom: i == checklist.length - 1 ? 0 : 8,
                                    ),
                                    padding: const EdgeInsets.all(10),
                                    decoration: BoxDecoration(
                                      color: isActive
                                          ? accentFg.withValues(
                                              alpha: isDark ? 0.14 : 0.08,
                                            )
                                          : Colors.transparent,
                                      borderRadius: BorderRadius.circular(10),
                                      border: Border.all(
                                        color: isActive
                                            ? accentFg.withValues(alpha: 0.65)
                                            : borderCol.withValues(alpha: 0.6),
                                      ),
                                    ),
                                    child: Column(
                                      crossAxisAlignment:
                                          CrossAxisAlignment.start,
                                      children: [
                                        Row(
                                          crossAxisAlignment:
                                              CrossAxisAlignment.start,
                                          children: [
                                            Padding(
                                              padding: const EdgeInsets.only(
                                                top: 1,
                                              ),
                                              child: Icon(
                                                item.done
                                                    ? Icons.check_circle_rounded
                                                    : (isActive
                                                          ? Icons
                                                                .play_circle_filled_rounded
                                                          : Icons
                                                                .radio_button_unchecked_rounded),
                                                size: 18,
                                                color: item.done
                                                    ? emeraldFg
                                                    : (isActive
                                                          ? accentFg
                                                          : mutedFg),
                                              ),
                                            ),
                                            const SizedBox(width: 8),
                                            Expanded(
                                              child: Column(
                                                crossAxisAlignment:
                                                    CrossAxisAlignment.start,
                                                children: [
                                                  Text(
                                                    item.title,
                                                    style: TextStyle(
                                                      fontSize: 13.5,
                                                      fontWeight:
                                                          item.done || isActive
                                                          ? FontWeight.w700
                                                          : FontWeight.w500,
                                                    ),
                                                  ),
                                                  const SizedBox(height: 2),
                                                  Text(
                                                    item.subtitle,
                                                    key: ValueKey(
                                                      'get-started-step-sub-$i',
                                                    ),
                                                    style: TextStyle(
                                                      fontSize: 12,
                                                      height: 1.35,
                                                      color: mutedFg,
                                                    ),
                                                  ),
                                                ],
                                              ),
                                            ),
                                          ],
                                        ),
                                        if (isActive) ...[
                                          const SizedBox(height: 8),
                                          Semantics(
                                            button: true,
                                            label: item.ctaLabel,
                                            child: FilledButton.tonalIcon(
                                              key: ValueKey(
                                                'get-started-step-cta-$i',
                                              ),
                                              style: FilledButton.styleFrom(
                                                minimumSize: const Size(48, 48),
                                                visualDensity:
                                                    VisualDensity.standard,
                                                tapTargetSize:
                                                    MaterialTapTargetSize
                                                        .padded,
                                              ),
                                              onPressed: item.onCta,
                                              icon: const Icon(
                                                Icons.arrow_forward_rounded,
                                                size: 17,
                                              ),
                                              label: Text(item.ctaLabel),
                                            ),
                                          ),
                                        ],
                                      ],
                                    ),
                                  );
                                }(),
                              ],
                            ],
                          ),
                        ),
                        const SizedBox(height: 14),

                        // ── Section 2: Start from a Template ──
                        Container(
                          key: const ValueKey('get-started-templates-section'),
                          width: double.infinity,
                          padding: const EdgeInsets.all(14),
                          decoration: BoxDecoration(
                            color: panelBg,
                            borderRadius: BorderRadius.circular(AppRadius.md),
                            border: Border.all(color: borderCol),
                          ),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Row(
                                key: _templatesSectionKey,
                                children: [
                                  Icon(
                                    Icons.grid_view_rounded,
                                    size: 18,
                                    color: accentFg,
                                  ),
                                  const SizedBox(width: 8),
                                  Expanded(
                                    child: Text(
                                      s.t(
                                        '템플릿으로 시작하기',
                                        'Start from a Template',
                                      ),
                                      style: const TextStyle(
                                        fontSize: 14.5,
                                        fontWeight: FontWeight.w700,
                                      ),
                                    ),
                                  ),
                                ],
                              ),
                              const SizedBox(height: 8),
                              Wrap(
                                spacing: 8,
                                runSpacing: 6,
                                children: [
                                  for (final cat in [
                                    ('all', s.t('전체', 'All')),
                                    ('pc', s.t('PC·CLI', 'PC & CLI')),
                                    ('cloud', s.t('클라우드', 'Cloud')),
                                    ('appbot', s.t('앱봇', 'App Bot')),
                                  ])
                                    ChoiceChip(
                                      key: ValueKey('template-cat-${cat.$1}'),
                                      visualDensity: VisualDensity.standard,
                                      materialTapTargetSize:
                                          MaterialTapTargetSize.padded,
                                      showCheckmark: false,
                                      shape: const StadiumBorder(),
                                      label: Text(cat.$2),
                                      selected: _selectedCategory == cat.$1,
                                      onSelected: (_) => setState(
                                        () => _selectedCategory = cat.$1,
                                      ),
                                    ),
                                ],
                              ),
                              const SizedBox(height: 10),
                              LayoutBuilder(
                                builder: (context, constraints) {
                                  final twoCols = constraints.maxWidth >= 520;
                                  const gap = 10.0;
                                  final cardWidth = twoCols
                                      ? (constraints.maxWidth - gap) / 2
                                      : constraints.maxWidth;
                                  return Wrap(
                                    spacing: gap,
                                    runSpacing: gap,
                                    children: [
                                      for (final tpl in visibleTemplates)
                                        () {
                                          final isOnline = c.botPeers.any(
                                            (p) =>
                                                p.isOnline &&
                                                tpl.matchesPeer(p),
                                          );
                                          final isPicked =
                                              _selectedTemplateId == tpl.id;
                                          final title = s.isEnglish
                                              ? tpl.titleEn
                                              : tpl.titleKo;
                                          final desc = s.isEnglish
                                              ? tpl.descEn
                                              : tpl.descKo;
                                          final transport = s.isEnglish
                                              ? tpl.transportEn
                                              : tpl.transportKo;
                                          return SizedBox(
                                            width: cardWidth,
                                            child: Semantics(
                                              button: true,
                                              label:
                                                  '$title${isOnline ? ', online' : ''}',
                                              child: Material(
                                                color: isDark
                                                    ? AppColors.darkPanel
                                                    : AppColors.lightCard,
                                                borderRadius:
                                                    BorderRadius.circular(12),
                                                child: InkWell(
                                                  key: ValueKey(
                                                    'template-card-${tpl.id}',
                                                  ),
                                                  borderRadius:
                                                      BorderRadius.circular(12),
                                                  onTap: () =>
                                                      _applyTemplate(tpl),
                                                  child: ConstrainedBox(
                                                    constraints:
                                                        const BoxConstraints(
                                                          minHeight: 48,
                                                        ),
                                                    child: Container(
                                                      padding:
                                                          const EdgeInsets.all(
                                                            12,
                                                          ),
                                                      decoration: BoxDecoration(
                                                        borderRadius:
                                                            BorderRadius.circular(
                                                              12,
                                                            ),
                                                        border: Border.all(
                                                          color: isPicked
                                                              ? accentFg
                                                              : borderCol,
                                                          width: isPicked
                                                              ? 1.5
                                                              : 1.0,
                                                        ),
                                                      ),
                                                      child: Column(
                                                        crossAxisAlignment:
                                                            CrossAxisAlignment
                                                                .start,
                                                        children: [
                                                          Row(
                                                            children: [
                                                              Icon(
                                                                tpl.icon,
                                                                size: 18,
                                                                color: accentFg,
                                                              ),
                                                              const SizedBox(
                                                                width: 6,
                                                              ),
                                                              Expanded(
                                                                child: Text(
                                                                  title,
                                                                  maxLines: 1,
                                                                  overflow:
                                                                      TextOverflow
                                                                          .ellipsis,
                                                                  style: const TextStyle(
                                                                    fontSize:
                                                                        13.5,
                                                                    fontWeight:
                                                                        FontWeight
                                                                            .w700,
                                                                  ),
                                                                ),
                                                              ),
                                                              if (isOnline)
                                                                Container(
                                                                  key: ValueKey(
                                                                    'template-online-badge-${tpl.id}',
                                                                  ),
                                                                  padding:
                                                                      const EdgeInsets.symmetric(
                                                                        horizontal:
                                                                            7,
                                                                        vertical:
                                                                            2,
                                                                      ),
                                                                  decoration: BoxDecoration(
                                                                    color:
                                                                        onlineBg,
                                                                    borderRadius:
                                                                        BorderRadius.circular(
                                                                          999,
                                                                        ),
                                                                    border: Border.all(
                                                                      color: onlineFg.withValues(
                                                                        alpha:
                                                                            0.45,
                                                                      ),
                                                                    ),
                                                                  ),
                                                                  child: Text(
                                                                    'online',
                                                                    style: TextStyle(
                                                                      fontSize:
                                                                          10.5,
                                                                      fontWeight:
                                                                          FontWeight
                                                                              .w700,
                                                                      color:
                                                                          onlineFg,
                                                                    ),
                                                                  ),
                                                                ),
                                                              const SizedBox(
                                                                width: 4,
                                                              ),
                                                              // Chevron hint that cards expand on tap.
                                                              Icon(
                                                                isPicked
                                                                    ? Icons
                                                                        .expand_less
                                                                    : Icons
                                                                        .expand_more,
                                                                size: 18,
                                                                color: mutedFg,
                                                              ),
                                                            ],
                                                          ),
                                                          const SizedBox(
                                                            height: 5,
                                                          ),
                                                          Text(
                                                            desc,
                                                            maxLines: 2,
                                                            overflow:
                                                                TextOverflow
                                                                    .ellipsis,
                                                            style: TextStyle(
                                                              fontSize: 12,
                                                              height: 1.35,
                                                              color: mutedFg,
                                                            ),
                                                          ),
                                                          const SizedBox(
                                                            height: 6,
                                                          ),
                                                          Text(
                                                            transport,
                                                            maxLines: 1,
                                                            overflow:
                                                                TextOverflow
                                                                    .ellipsis,
                                                            style: TextStyle(
                                                              fontSize: 11,
                                                              fontFamily:
                                                                  'monospace',
                                                              fontWeight:
                                                                  FontWeight
                                                                      .w600,
                                                              color: accentFg,
                                                            ),
                                                          ),
                                                          if (isPicked)
                                                            _TemplateSetupDetail(
                                                              key: ValueKey(
                                                                'template-card-detail-${tpl.id}',
                                                              ),
                                                              templateId:
                                                                  tpl.id,
                                                              isEnglish:
                                                                  s.isEnglish,
                                                              hubUrl:
                                                                  c.activeHub
                                                                      ?.url ??
                                                                  'https://<your-hub>',
                                                              steps:
                                                                  _templateSetupSteps(
                                                                    s,
                                                                    tpl,
                                                                  ),
                                                              copied:
                                                                  _copiedTemplateId ==
                                                                      tpl.id,
                                                              onCopy: () =>
                                                                  _copyTemplateSnippet(
                                                                    tpl.id,
                                                                    c.activeHub
                                                                            ?.url ??
                                                                        'https://<your-hub>',
                                                                  ),
                                                              showOpenChat:
                                                                  isOnline,
                                                              onOpenChat:
                                                                  _openChatFromTemplate,
                                                            ),
                                                        ],
                                                      ),
                                                    ),
                                                  ),
                                                ),
                                              ),
                                            ),
                                          );
                                        }(),
                                    ],
                                  );
                                },
                              ),
                            ],
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}

/// Inline setup guide shown inside a selected template card: per-template
/// connection steps, a copyable hub URL snippet, a 1-tap copy button with
/// inline "copied" feedback, and (for online bots) a 1-tap open-chat button.
class _TemplateSetupDetail extends StatelessWidget {
  const _TemplateSetupDetail({
    super.key,
    required this.templateId,
    required this.isEnglish,
    required this.hubUrl,
    required this.steps,
    required this.copied,
    required this.onCopy,
    required this.showOpenChat,
    required this.onOpenChat,
  });

  final String templateId;
  final bool isEnglish;
  final String hubUrl;
  final List<String> steps;
  final bool copied;
  final VoidCallback onCopy;
  final bool showOpenChat;
  final VoidCallback onOpenChat;

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final accentFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final mutedFg =
        isDark ? AppColors.darkSoft : AppColors.slateLightText;
    final panelBg = isDark ? AppColors.darkPanel : AppColors.lightBg;

    String t(String ko, String en) => isEnglish ? en : ko;

    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: panelBg,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: accentFg.withValues(alpha: 0.35)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          for (final step in steps)
            Padding(
              padding: const EdgeInsets.only(bottom: 2),
              child: Text(
                step,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 11,
                  height: 1.35,
                  color: mutedFg,
                ),
              ),
            ),
          const SizedBox(height: 6),
          SelectableText(
            hubUrl,
            maxLines: 1,
            style: TextStyle(
              fontSize: 11,
              fontFamily: 'monospace',
              fontWeight: FontWeight.w600,
              color: accentFg,
            ),
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              OutlinedButton.icon(
                key: ValueKey('template-card-copy-$templateId'),
                onPressed: onCopy,
                style: OutlinedButton.styleFrom(
                  visualDensity: VisualDensity.compact,
                  minimumSize: const Size(0, 36),
                  padding: const EdgeInsets.symmetric(horizontal: 10),
                  foregroundColor: accentFg,
                  side: BorderSide(color: accentFg.withValues(alpha: 0.5)),
                ),
                icon: const Icon(Icons.copy_rounded, size: 14),
                label: Text(
                  copied ? t('복사됨', 'Copied') : t('명령어 복사', 'Copy command'),
                  style: const TextStyle(
                    fontSize: 11.5,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              if (showOpenChat)
                FilledButton.icon(
                  key: ValueKey('template-card-open-chat-$templateId'),
                  onPressed: onOpenChat,
                  style: FilledButton.styleFrom(
                    backgroundColor: accentFg,
                    foregroundColor: isDark
                        ? AppColors.darkPanel
                        : Colors.white,
                    visualDensity: VisualDensity.compact,
                    minimumSize: const Size(0, 36),
                    padding: const EdgeInsets.symmetric(horizontal: 10),
                  ),
                  icon: const Icon(Icons.chat_bubble_rounded, size: 14),
                  label: Text(
                    t('대화방 열기', 'Open chat'),
                    style: const TextStyle(
                      fontSize: 11.5,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
            ],
          ),
        ],
      ),
    );
  }
}

/// Pastel-tinted rounded icon badge shared by HubsTab section headers and
/// settings rows so the Manage area keeps one cute, cohesive accent treatment
/// (mirrors the Kubai menu-row badge geometry: 32dp, [AppRadius.sm] corners,
/// soft accent tint with a matching hairline border).
class _PastelIconBadge extends StatelessWidget {
  const _PastelIconBadge({required this.accent, required this.child, this.size = 32});

  final Color accent;
  final Widget child;
  final double size;

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    return Container(
      width: size,
      height: size,
      decoration: BoxDecoration(
        color: accent.withValues(alpha: isDark ? 0.15 : 0.11),
        borderRadius: BorderRadius.circular(AppRadius.sm),
        border: Border.all(
          color: accent.withValues(alpha: isDark ? 0.30 : 0.22),
          width: 0.8,
        ),
      ),
      alignment: Alignment.center,
      child: child,
    );
  }
}
