part of '../peers_tab.dart';

enum _AddBotView { loading, ask, product, question, guide, manual }

/// Asks the bot what it is before anything is chosen, then shows the one way
/// to connect it. Pops with the bot only when one was registered here.
class _AddBotSheet extends StatefulWidget {
  const _AddBotSheet({required this.s, required this.controller});

  final AppStrings s;
  final HubController controller;

  @override
  State<_AddBotSheet> createState() => _AddBotSheetState();
}

class _AddBotSheetState extends State<_AddBotSheet> {
  final TextEditingController _replyCtrl = TextEditingController();
  final TextEditingController _nameCtrl = TextEditingController();
  final Map<String, String> _answers = <String, String>{};

  _AddBotView _view = _AddBotView.loading;

  /// The hub's opening answer; `null` when it cannot be asked.
  BotDiscovery? _start;
  BotDiscovery? _found;
  BotDiscoveryQuestion? _question;
  bool _busy = false;
  String? _error;

  /// The bot registered for a command of its own, and that command.
  PeerInfo? _made;
  bool _reusedExisting = false;
  ({String command, int minutes})? _once;

  /// The box copied last, so that its button can say so.
  String? _copied;

  AppStrings get s => widget.s;

  @override
  void initState() {
    super.initState();
    unawaited(_loadStart());
  }

  @override
  void dispose() {
    _replyCtrl.dispose();
    _nameCtrl.dispose();
    super.dispose();
  }

  Future<void> _loadStart() async {
    BotDiscovery? start;
    try {
      start = await widget.controller.discoverBot(lang: s.languageCode);
    } catch (_) {
      // An older hub, or none to reach: the form below still works.
    }
    if (!mounted) return;
    final usable = start != null && start.firstText.isNotEmpty;
    setState(() {
      _start = usable ? start : null;
      _view = usable ? _AddBotView.ask : _AddBotView.manual;
    });
  }

  Future<void> _find() async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final found = await widget.controller.discoverBot(
        reply: _replyCtrl.text,
        answers: Map<String, String>.of(_answers),
        lang: s.languageCode,
      );
      if (!mounted) return;
      setState(() {
        _busy = false;
        _show(found);
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = s.t('허브에 물어보지 못했어요: $e', 'Could not ask the hub: $e');
      });
    }
  }

  void _show(BotDiscovery? found) {
    if (found == null) {
      _error = s.t(
        '이 앱이 모르는 안내예요. 앱을 업데이트하거나 직접 골라 주세요.',
        'This app does not know that guide. Update the app or choose manually.',
      );
      return;
    }
    _copied = null;
    _found = found;
    switch (found.state) {
      case BotDiscoveryState.secret:
      case BotDiscoveryState.unreadable:
        _error = found.message;
        _view = _AddBotView.ask;
      case BotDiscoveryState.question:
        _question = found.questions.first;
        _view = _AddBotView.question;
      case BotDiscoveryState.guide:
        _nameCtrl.text = found.guide!.alias;
        _view = _AddBotView.guide;
      case BotDiscoveryState.ask:
      case BotDiscoveryState.unknown:
        _view = _AddBotView.product;
    }
  }

  void _findFromReply() {
    if (_replyCtrl.text.trim().isEmpty) {
      setState(
        () => _error = s.t(
          '봇이 보낸 답을 먼저 붙여넣어 주세요.',
          'Paste the reply from the bot first.',
        ),
      );
      return;
    }
    FocusScope.of(context).unfocus();
    _answers.clear();
    unawaited(_find());
  }

  void _answer(String key, String value) {
    if (key == 'product' && value.isEmpty) {
      final where = _start!.questions
          .where((question) => question.key == 'surface')
          .firstOrNull;
      if (where == null) return _open(_AddBotView.manual);
      setState(() => _question = where);
      return _open(_AddBotView.question);
    }
    _answers[key] = value;
    unawaited(_find());
  }

  void _open(_AddBotView view) => setState(() {
    _view = view;
    _error = null;
    _copied = null;
  });

  void _restart() {
    _answers.clear();
    _replyCtrl.clear();
    _found = null;
    _made = null;
    _reusedExisting = false;
    _once = null;
    _open(_AddBotView.ask);
  }

  String _peerCanonicalAlias(PeerInfo peer) {
    final alias = (peer.alias ?? '').trim();
    return alias.isNotEmpty ? alias : peer.label.trim();
  }

  List<PeerInfo> get _pendingSingleCliPeers =>
      widget.controller.peers.where(isNeverConnectedPendingCliPeer).toList();

  PeerInfo? _findExistingPeerByAlias(String rawAlias) {
    final target = rawAlias.trim().toLowerCase();
    if (target.isEmpty) return null;
    for (final peer in widget.controller.peers) {
      if (_made != null && peer.id == _made!.id) continue;
      final alias = (peer.alias ?? '').trim().toLowerCase();
      final display = (peer.displayName ?? '').trim().toLowerCase();
      final label = peer.label.trim().toLowerCase();
      if (alias == target || display == target || label == target) {
        return peer;
      }
    }
    return null;
  }

  String _aliasConflictMessage(PeerInfo peer) {
    if (peer.isOnline) {
      return s.t(
        "'${peer.label}' 이름은 이미 온라인 봇이 사용 중이에요. 다른 이름을 입력하거나 봇 목록에서 재연결 가이드를 열어 주세요.",
        "'${peer.label}' is already used by an online bot. Enter another name or open its reconnect guide in the Bots tab.",
      );
    }
    if (isSingleCliCompatiblePeer(peer)) {
      return s.t(
        "'${peer.label}'은 이미 연결된 적이 있는 오프라인 봇이에요. 새 봇은 다른 이름을 입력하고, 기존 봇을 다시 연결하려면 봇 목록에서 재연결 가이드를 열어 주세요.",
        "'${peer.label}' is an offline bot that was already connected before. Enter a different name for a new bot, or reconnect it from the Bots tab.",
      );
    }
    return s.t(
      "'${peer.label}' 이름은 이미 사용 중인 다른 유형의 봇이에요. 다른 이름을 입력해 주세요.",
      "'${peer.label}' is already used by another bot type. Please enter a different name.",
    );
  }

  String _explicitPendingReuseRequiredMessage(PeerInfo peer) => s.t(
    "아직 연결되지 않은 기존 대기 봇 '${peer.label}'이 있어요. 이름만으로 자동 재연결하지 않으니 위의 '기존 대기 봇에 재발급' 버튼을 직접 눌러 주세요.",
    "An existing pending bot '${peer.label}' already uses this name. Tap 'Reissue for existing pending bot' above to reuse it explicitly.",
  );

  Future<void> _copy(String id, String text) async {
    await Clipboard.setData(ClipboardData(text: text));
    if (mounted) setState(() => _copied = id);
  }

  /// Registers a brand-new CLI bot or — ONLY when [reusePeer] is explicitly
  /// chosen by the user and verified as never-connected pending — reuses that
  /// existing peer ID with `reconnect: true`. Never implicitly reconnects an
  /// existing peer by alias alone.
  Future<void> _makeCommand({PeerInfo? reusePeer}) async {
    if (reusePeer != null) {
      if (!isNeverConnectedPendingCliPeer(reusePeer)) {
        setState(() => _error = _aliasConflictMessage(reusePeer));
        return;
      }
      _nameCtrl.text = _peerCanonicalAlias(reusePeer);
    }
    final alias = _nameCtrl.text.trim();
    if (alias.isEmpty) {
      setState(
        () => _error = s.t('봇 이름을 입력해 주세요.', 'Please enter a bot name.'),
      );
      return;
    }

    if (reusePeer == null && _made == null) {
      final matched = _findExistingPeerByAlias(alias);
      if (matched != null) {
        setState(
          () => _error = isNeverConnectedPendingCliPeer(matched)
              ? _explicitPendingReuseRequiredMessage(matched)
              : _aliasConflictMessage(matched),
        );
        return;
      }
    }

    final isReusing = reusePeer != null;
    final reconnect = isReusing || _reusedExisting || _once != null;
    setState(() {
      _busy = true;
      _error = null;
      _copied = null;
    });
    try {
      final bot =
          reusePeer ??
          _made ??
          await widget.controller.createMcpBot(alias: alias, role: 'cli');
      _made = bot;
      if (isReusing) _reusedExisting = true;
      final once = await widget.controller.createConnectCommand(
        bot.id,
        adapterKind: 'cli_sse',
        lang: s.languageCode,
        reconnect: reconnect,
      );
      if (!mounted) return;
      setState(() {
        _busy = false;
        _once = once;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = s.t(
          '연결 명령을 만들지 못했어요: $e',
          'Could not make the connect command: $e',
        );
      });
    }
  }

  Future<void> _register(BotGuide guide) async {
    final alias = _nameCtrl.text.trim();
    if (alias.isEmpty) {
      setState(
        () => _error = s.t('봇 이름을 입력해 주세요.', 'Please enter a bot name.'),
      );
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final created = await widget.controller.createMcpBot(
        alias: alias,
        role: guide.role,
      );
      if (!mounted) return;
      Navigator.of(context).pop(created);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = s.t('봇 등록 실패: $e', 'Failed to add bot: $e');
      });
    }
  }

  String _connectCommand(BotGuide guide, {required bool includeToken}) {
    final coding = guide.command != 'openbot' && guide.command != 'hermes';
    final name = _nameCtrl.text.trim();
    return widget.controller.buildPcLauncherCommand(
      cli: coding ? 'auto' : guide.command,
      peerLabel: name.isEmpty ? guide.alias : name,
      includeToken: includeToken,
      headless: coding,
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final errorColor = theme.brightness == Brightness.dark
        ? const Color(0xFFFDA4AF)
        : AppColors.roseLightText;
    final manual = _view == _AddBotView.manual;
    return AppSheetSafeArea(
      padding: const EdgeInsets.all(20),
      child: SingleChildScrollView(
        // A new view starts at its top, not where the last one was scrolled to.
        key: ValueKey('add-bot-view-${_view.name}-${_question?.key}'),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Semantics(
              header: true,
              child: Text(
                s.t('새 봇 추가', 'Add New Bot'),
                style: const TextStyle(
                  fontSize: 16,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ),
            const SizedBox(height: 12),
            ...switch (_view) {
              _AddBotView.loading => const [
                Padding(
                  padding: EdgeInsets.symmetric(vertical: 32),
                  child: Center(child: CircularProgressIndicator()),
                ),
              ],
              _AddBotView.ask => _buildAsk(theme),
              _AddBotView.product => _buildProduct(theme),
              _AddBotView.question => _buildQuestion(theme),
              _AddBotView.guide => _buildGuide(theme, _found!.guide!),
              _AddBotView.manual => [
                _ManualBotForm(s: s, controller: widget.controller),
              ],
            },
            if (_error != null && !manual) ...[
              const SizedBox(height: 10),
              Semantics(
                liveRegion: true,
                child: Text(
                  _error!,
                  key: const ValueKey('add-bot-error'),
                  style: TextStyle(fontSize: 12.5, color: errorColor),
                ),
              ),
            ],
            if (_busy) ...[
              const SizedBox(height: 10),
              const LinearProgressIndicator(),
            ],
            if (_start != null) ...[const SizedBox(height: 4), _buildFooter()],
          ],
        ),
      ),
    );
  }

  Widget _buildFooter() => Wrap(
    alignment: WrapAlignment.spaceBetween,
    children: [
      if (_view == _AddBotView.ask)
        _link(
          'add-bot-no-reply-btn',
          s.t('봇의 답을 못 받았어요', 'The bot did not answer'),
          () {
            _replyCtrl.clear();
            _open(_AddBotView.product);
          },
        )
      else
        _link(
          'add-bot-restart-btn',
          _view == _AddBotView.manual
              ? s.t('봇에게 먼저 묻기', 'Ask the bot first')
              : s.t('처음부터 다시', 'Start over'),
          _restart,
        ),
      if (_view != _AddBotView.manual)
        _link(
          'add-bot-manual-btn',
          s.t('직접 고르기', 'Choose manually'),
          () => _open(_AddBotView.manual),
        ),
    ],
  );

  Widget _link(String key, String label, VoidCallback onPressed) => TextButton(
    key: ValueKey(key),
    style: TextButton.styleFrom(
      minimumSize: const Size(48, 48),
      visualDensity: VisualDensity.standard,
      padding: const EdgeInsets.symmetric(horizontal: 4),
    ),
    onPressed: _busy ? null : onPressed,
    child: Text(label),
  );

  Widget _primary(String key, String label, VoidCallback onPressed) =>
      FilledButton(
        key: ValueKey(key),
        style: FilledButton.styleFrom(
          minimumSize: const Size(48, 48),
          visualDensity: VisualDensity.standard,
        ),
        onPressed: _busy ? null : onPressed,
        child: Text(label, textAlign: TextAlign.center),
      );

  Widget _muted(ThemeData theme, String text) => Text(
    text,
    style: TextStyle(
      fontSize: 12.5,
      height: 1.4,
      color: theme.colorScheme.onSurface.withValues(alpha: 0.72),
    ),
  );

  Widget _title(String text) => Text(
    text,
    style: const TextStyle(
      fontSize: 14,
      height: 1.35,
      fontWeight: FontWeight.w600,
    ),
  );

  List<Widget> _buildAsk(ThemeData theme) {
    final text = _start!.firstText;
    return [
      _muted(
        theme,
        s.t(
          '봇의 종류를 몰라도 돼요. 봇에게 물어보고 맞는 방법 하나를 알려 드려요.',
          'You do not need to know the type. We ask the bot and show the one way that fits.',
        ),
      ),
      const SizedBox(height: 14),
      _title(
        s.t('1. 이 글을 연결할 봇에게 보내세요', '1. Send this text to the bot to connect'),
      ),
      const SizedBox(height: 8),
      _CopyBox(
        s: s,
        id: 'first-text',
        text: text,
        maxLines: 4,
        copied: _copied == 'first-text',
        onCopy: () => _copy('first-text', text),
      ),
      const SizedBox(height: 14),
      _title(s.t('2. 봇의 답을 그대로 붙여넣으세요', '2. Paste its reply as it is')),
      const SizedBox(height: 8),
      TextField(
        key: const ValueKey('add-bot-reply-field'),
        controller: _replyCtrl,
        enabled: !_busy,
        minLines: 3,
        maxLines: 5,
        onChanged: (_) {
          if (_error != null) setState(() => _error = null);
        },
        decoration: InputDecoration(
          hintText: s.t('[봇 확인] 으로 시작하는 답', 'The reply that starts with [bot check]'),
        ),
      ),
      const SizedBox(height: 12),
      _primary(
        'add-bot-find-btn',
        s.t('맞는 방법 찾기', 'Find the right way'),
        _findFromReply,
      ),
    ];
  }

  List<Widget> _buildProduct(ThemeData theme) {
    final undecided = _found?.state == BotDiscoveryState.unknown;
    return [
      if (undecided) ...[_muted(theme, _found!.message), const SizedBox(height: 12)],
      _title(s.t('어떤 봇인가요?', 'Which bot is it?')),
      const SizedBox(height: 8),
      _options('product', [
        for (final product in _start!.products)
          // "Something else" has already been asked about by now.
          if (!undecided || product.value.isNotEmpty) product,
      ]),
    ];
  }

  List<Widget> _buildQuestion(ThemeData theme) {
    final question = _question!;
    return [
      _title(question.title),
      if (question.why.isNotEmpty) ...[
        const SizedBox(height: 4),
        _muted(theme, question.why),
      ],
      const SizedBox(height: 10),
      _options(question.key, question.options),
    ];
  }

  Widget _options(String key, List<BotDiscoveryOption> options) => Wrap(
    spacing: 8,
    runSpacing: 8,
    children: [
      for (final option in options)
        OutlinedButton(
          key: ValueKey('add-bot-answer-$key-${option.value}'),
          style: OutlinedButton.styleFrom(
            minimumSize: const Size(64, 48),
            visualDensity: VisualDensity.standard,
          ),
          onPressed: _busy ? null : () => _answer(key, option.value),
          child: Text(option.label),
        ),
    ],
  );

  List<Widget> _buildGuide(ThemeData theme, BotGuide guide) {
    final registers = guide.action == BotGuideAction.register;
    return [
      Semantics(
        liveRegion: true,
        child: Text(
          guide.headline,
          key: const ValueKey('add-bot-guide-headline'),
          style: const TextStyle(
            fontSize: 15,
            height: 1.35,
            fontWeight: FontWeight.w700,
          ),
        ),
      ),
      const SizedBox(height: 4),
      _muted(theme, guide.reason),
      const SizedBox(height: 14),
      for (final (index, step) in guide.steps.indexed) ...[
        _title('${index + 1}. ${step.title}'),
        if (step.note.isNotEmpty) ...[
          const SizedBox(height: 3),
          _muted(theme, step.note),
        ],
        // The name to register with is in the field below.
        if (step.code.isNotEmpty && !(registers && step.code == guide.alias)) ...[
          const SizedBox(height: 6),
          _CopyBox(
            s: s,
            id: 'step-$index',
            text: step.code,
            copied: _copied == 'step-$index',
            onCopy: () => _copy('step-$index', step.code),
          ),
        ],
        if (index == guide.actionStep) ...[
          const SizedBox(height: 14),
          ..._buildGuideAction(theme, guide),
        ],
        const SizedBox(height: 14),
      ],
      if (guide.limits.isNotEmpty) ...[
        _title(s.t('알아 두세요', 'Good to know')),
        for (final limit in guide.limits) ...[
          const SizedBox(height: 4),
          _muted(theme, '· $limit'),
        ],
      ],
    ];
  }

  /// What is done on this phone: registering the bot, or copying its command.
  List<Widget> _buildGuideAction(ThemeData theme, BotGuide guide) => [
    TextField(
      key: const ValueKey('add-bot-guide-name-field'),
      controller: _nameCtrl,
      enabled: !_busy && _made == null,
      onChanged: (_) => setState(() {
        _error = null;
        _copied = null;
      }),
      decoration: InputDecoration(
        labelText: s.t('봇 이름 (한글 가능)', 'Bot Name'),
      ),
    ),
    const SizedBox(height: 10),
    if (guide.action == BotGuideAction.register)
      _primary(
        'add-bot-guide-register-btn',
        s.t('등록하고 연결 글 받기', 'Register and get the setup text'),
        () => unawaited(_register(guide)),
      )
    else if (guide.usesHubToken || !_hubHasToken)
      ..._buildHubTokenCommand(theme, guide)
    else
      ..._buildOneTimeCommand(theme),
  ];

  bool get _hubHasToken =>
      (widget.controller.activeHub?.token.trim() ?? '').isNotEmpty;

  /// For one bot: the command trades a code for a token that is good for this
  /// bot only.
  List<Widget> _buildOneTimeCommand(ThemeData theme) {
    final once = _once;
    if (once == null) {
      final isDark = theme.brightness == Brightness.dark;
      final typedAlias = _nameCtrl.text.trim();
      final matched = _made == null
          ? _findExistingPeerByAlias(typedAlias)
          : null;
      final matchedPending =
          (matched != null && isNeverConnectedPendingCliPeer(matched))
          ? matched
          : null;
      final matchedConflict = (matched != null && matchedPending == null)
          ? matched
          : null;
      final pendingPeers = _made == null
          ? _pendingSingleCliPeers
          : const <PeerInfo>[];
      final calloutBg = isDark ? AppColors.darkCard : const Color(0xFFF0FDFA);
      final calloutBorder = isDark
          ? AppColors.primaryBorder
          : const Color(0xFF0F766E).withValues(alpha: 0.45);
      final warningColor = AppColors.amberTextFor(theme.brightness);

      return [
        if (matchedConflict != null) ...[
          Semantics(
            liveRegion: true,
            child: Container(
              key: const ValueKey('add-bot-alias-conflict-notice'),
              width: double.infinity,
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: isDark ? AppColors.darkPanel : AppColors.lightBg,
                borderRadius: BorderRadius.circular(AppRadius.sm),
                border: Border.all(
                  color: warningColor.withValues(alpha: 0.5),
                ),
              ),
              child: Text(
                _aliasConflictMessage(matchedConflict),
                style: TextStyle(
                  fontSize: 12.2,
                  height: 1.4,
                  fontWeight: FontWeight.w600,
                  color: warningColor,
                ),
              ),
            ),
          ),
          const SizedBox(height: 10),
        ] else if (matchedPending != null) ...[
          Semantics(
            liveRegion: true,
            child: Container(
              key: const ValueKey('add-bot-reuse-pending-banner'),
              width: double.infinity,
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: calloutBg,
                borderRadius: BorderRadius.circular(AppRadius.sm),
                border: Border.all(color: calloutBorder),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(
                    s.t(
                      "아직 연결되지 않은 기존 대기 봇 '${matchedPending.label}'이 있어요. 새 봇 대신 이 봇에 1회용 명령을 다시 발급하려면 아래 버튼을 직접 눌러 주세요.",
                      "Existing never-connected pending bot '${matchedPending.label}' matches this name. Tap the button below to explicitly reissue its one-time command.",
                    ),
                    style: const TextStyle(fontSize: 12.2, height: 1.4),
                  ),
                  const SizedBox(height: 8),
                  OutlinedButton.icon(
                    key: const ValueKey('add-bot-confirm-reuse-pending-btn'),
                    style: OutlinedButton.styleFrom(
                      minimumSize: const Size(48, 48),
                      visualDensity: VisualDensity.standard,
                      tapTargetSize: MaterialTapTargetSize.padded,
                    ),
                    onPressed: _busy
                        ? null
                        : () => unawaited(
                            _makeCommand(reusePeer: matchedPending),
                          ),
                    icon: const Icon(Icons.refresh_rounded, size: 17),
                    label: Text(
                      s.t(
                        '기존 대기 봇에 재발급',
                        'Reissue for existing pending bot',
                      ),
                      textAlign: TextAlign.center,
                    ),
                  ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 10),
        ] else if (pendingPeers.isNotEmpty) ...[
          Container(
            key: const ValueKey('add-bot-pending-peers-card'),
            width: double.infinity,
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(
              color: calloutBg,
              borderRadius: BorderRadius.circular(AppRadius.sm),
              border: Border.all(color: calloutBorder),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(
                  s.t(
                    '아직 연결되지 않은 기존 CLI 봇이 있어요',
                    'Existing pending CLI bot waiting to connect',
                  ),
                  style: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 3),
                _muted(
                  theme,
                  s.t(
                    '새 봇을 중복으로 만들지 않고 기존 봇의 1회용 연결 명령을 바로 다시 발급할 수 있어요.',
                    'Reissue a one-time command for an existing bot instead of creating a duplicate.',
                  ),
                ),
                const SizedBox(height: 8),
                for (final pending in pendingPeers.take(3)) ...[
                  OutlinedButton.icon(
                    key: ValueKey('add-bot-reuse-peer-${pending.id}'),
                    style: OutlinedButton.styleFrom(
                      minimumSize: const Size(48, 48),
                      visualDensity: VisualDensity.standard,
                      tapTargetSize: MaterialTapTargetSize.padded,
                    ),
                    onPressed: _busy
                        ? null
                        : () => unawaited(_makeCommand(reusePeer: pending)),
                    icon: const Icon(Icons.refresh_rounded, size: 17),
                    label: Text(
                      s.t(
                        '${pending.label} 1회용 명령 다시 발급',
                        'Reissue one-time command for ${pending.label}',
                      ),
                      textAlign: TextAlign.center,
                    ),
                  ),
                  if (pending != pendingPeers.take(3).last)
                    const SizedBox(height: 6),
                ],
              ],
            ),
          ),
          const SizedBox(height: 10),
        ],
        _muted(
          theme,
          s.t(
            '이 봇만 쓰는 1회용 명령을 만들어요. 허브 전체 토큰은 넣지 않아요.',
            'Makes a one-time command for this bot only. It never holds the hub token.',
          ),
        ),
        const SizedBox(height: 10),
        _primary(
          'add-bot-make-command-btn',
          s.t('연결 명령 만들기', 'Make the connect command'),
          () => unawaited(_makeCommand()),
        ),
      ];
    }
    return [
      _CopyBox(s: s, id: 'command', text: once.command, maxLines: 4),
      const SizedBox(height: 4),
      _muted(
        theme,
        s.t(
          '${once.minutes}분 안에 컴퓨터 한 대에서만 쓸 수 있어요.',
          'Works on one computer, within ${once.minutes} minutes.',
        ),
      ),
      const SizedBox(height: 10),
      _copyCommand(once.command, s.t('연결 명령 복사', 'Copy the connect command')),
      _link(
        'add-bot-remake-command-btn',
        s.t('시간이 지났으면 새로 만들기', 'Make a new one if it ran out'),
        () => unawaited(_makeCommand()),
      ),
    ];
  }

  /// For a host that registers bots by itself, which still takes the hub token.
  List<Widget> _buildHubTokenCommand(ThemeData theme, BotGuide guide) {
    final command = _connectCommand(guide, includeToken: true);
    final shown = _connectCommand(guide, includeToken: false);
    return [
      _CopyBox(s: s, id: 'command', text: shown),
      // A hub without a token has nothing to guard.
      if (_hubHasToken) ...[
        const SizedBox(height: 8),
        Text(
          s.t(
            '본인만 쓰는 컴퓨터에서만 실행하세요. 복사한 명령에는 허브 전체를 관리하는 토큰이 들어가요. 화면에는 가렸어요.',
            'Run it only on a computer that is yours alone. The copied command holds the token that controls the whole hub. It is hidden here.',
          ),
          key: const ValueKey('add-bot-own-computer-notice'),
          style: TextStyle(
            fontSize: 12.5,
            height: 1.4,
            fontWeight: FontWeight.w600,
            color: AppColors.amberTextFor(theme.brightness),
          ),
        ),
      ],
      const SizedBox(height: 10),
      _copyCommand(
        command,
        _hubHasToken
            ? s.t('내 컴퓨터용 명령 복사', 'Copy for my own computer')
            : s.t('연결 명령 복사', 'Copy the connect command'),
      ),
    ];
  }

  Widget _copyCommand(String command, String label) => _primary(
    'add-bot-copy-command-btn',
    _copied == 'command' ? s.t('복사했어요', 'Copied') : label,
    () => _copy('command', command),
  );
}

/// Text to take somewhere else, with its own copy button when [onCopy] is set.
class _CopyBox extends StatelessWidget {
  const _CopyBox({
    required this.s,
    required this.id,
    required this.text,
    this.maxLines,
    this.copied = false,
    this.onCopy,
  });

  final AppStrings s;
  final String id;
  final String text;
  final int? maxLines;
  final bool copied;
  final VoidCallback? onCopy;

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    return Container(
      padding: EdgeInsets.fromLTRB(12, 10, onCopy == null ? 12 : 0, 10),
      decoration: BoxDecoration(
        color: isDark ? AppColors.darkBg : AppColors.chatBgLight,
        borderRadius: BorderRadius.circular(AppRadius.sm),
        border: Border.all(
          color: isDark ? AppColors.darkBorder : AppColors.docHairlineLight,
        ),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Expanded(
            child: Text(
              text,
              key: ValueKey('add-bot-copy-text-$id'),
              maxLines: maxLines,
              overflow: maxLines == null ? null : TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 12.5, height: 1.45),
            ),
          ),
          if (onCopy != null)
            IconButton(
              key: ValueKey('add-bot-copy-$id'),
              constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
              tooltip: copied ? s.t('복사했어요', 'Copied') : s.t('복사', 'Copy'),
              onPressed: onCopy,
              icon: Icon(
                copied ? Icons.check_rounded : Icons.copy_rounded,
                size: 19,
              ),
            ),
        ],
      ),
    );
  }
}

/// The form for someone who already knows the kind of bot, and for hubs that
/// cannot work it out.
class _ManualBotForm extends StatefulWidget {
  const _ManualBotForm({required this.s, required this.controller});

  final AppStrings s;
  final HubController controller;

  @override
  State<_ManualBotForm> createState() => _ManualBotFormState();
}

class _ManualBotFormState extends State<_ManualBotForm> {
  static const _botTypes = <String, List<String>>{
    'pickle': ['📱 앱봇 (피클 · 부이)', '📱 App Bot (Pickle · Bui)'],
    'muse': ['☁️ 클라우드 봇 (뮤즈 · 그록봇)', '☁️ Cloud Bot (Muse · GrokBot)'],
    'cli': [
      '💻 내 PC·서버 봇 (OpenBot · CLI)',
      '💻 PC · Server Bot (OpenBot · CLI)',
    ],
    'mcp': ['💬 AI 앱 (Claude · Cursor)', '💬 AI App (Claude · Cursor)'],
  };

  late final TextEditingController _aliasCtrl;
  late final TextEditingController _summaryCtrl;
  String _role = 'pickle';
  bool _submitting = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _aliasCtrl = TextEditingController();
    _summaryCtrl = TextEditingController();
  }

  @override
  void dispose() {
    _aliasCtrl.dispose();
    _summaryCtrl.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final s = widget.s;
    final alias = _aliasCtrl.text.trim();
    if (alias.isEmpty) {
      setState(
        () => _error = s.t('봇 이름을 입력해 주세요.', 'Please enter a bot name.'),
      );
      return;
    }
    setState(() {
      _submitting = true;
      _error = null;
    });
    try {
      final created = await widget.controller.createMcpBot(
        alias: alias,
        role: _role,
        summary: _summaryCtrl.text.trim(),
      );
      if (!mounted) return;
      Navigator.of(context).pop(created);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _submitting = false;
        _error = s.t('봇 등록 실패: $e', 'Failed to add bot: $e');
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.s;
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final errorColor = isDark
        ? const Color(0xFFFDA4AF)
        : AppColors.roseLightText;
    final mutedColor = theme.colorScheme.onSurface.withValues(alpha: 0.72);
    final calloutBg = isDark ? AppColors.darkCard : const Color(0xFFF0FDFA);
    final calloutBorder = isDark
        ? AppColors.primaryBorder
        : const Color(0xFF0F766E).withValues(alpha: 0.45);
    final badgeBg = isDark ? AppColors.livePillBg : const Color(0xFFCCFBF1);
    final badgeFg = isDark ? AppColors.livePillText : const Color(0xFF0A4F48);
    final secondaryFg = isDark ? AppColors.darkSoft : AppColors.slateLightText;

    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        TextField(
          key: const ValueKey('add-bot-alias-field'),
          controller: _aliasCtrl,
          enabled: !_submitting,
          textInputAction: TextInputAction.next,
          onChanged: (_) {
            if (_error != null) setState(() => _error = null);
          },
          decoration: InputDecoration(
            labelText: s.t('봇 이름 (한글 가능)', 'Bot Name'),
            hintText: s.t(
              '예: 피클, 부이, 뮤즈, 맥비서',
              'e.g. Pickle, Bui, Muse, Mac Assistant',
            ),
          ),
        ),
        const SizedBox(height: 10),
        TextField(
          key: const ValueKey('add-bot-summary-field'),
          controller: _summaryCtrl,
          enabled: !_submitting,
          textInputAction: TextInputAction.done,
          onSubmitted: (_) => _submitting ? null : _submit(),
          decoration: InputDecoration(
            labelText: s.t('역할 요약 (선택)', 'Summary (Optional)'),
            hintText: s.t(
              '예: 리서치·일정 정리 봇',
              'e.g. Research & scheduling bot',
            ),
          ),
        ),
        const SizedBox(height: 10),
        Wrap(
          spacing: 8,
          runSpacing: 6,
          children: [
            for (final entry in _botTypes.entries)
              ChoiceChip(
                key: ValueKey('add-bot-type-chip-${entry.key}'),
                label: entry.key == 'cli'
                    ? Column(
                        mainAxisSize: MainAxisSize.min,
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            s.t(entry.value[0], entry.value[1]),
                            softWrap: true,
                          ),
                          Text(
                            s.t(
                              'OpenBot · Hermes · CLI',
                              'OpenBot · Hermes · CLI',
                            ),
                            style: TextStyle(
                              fontSize: 10.5,
                              color: mutedColor,
                            ),
                          ),
                        ],
                      )
                    : Text(s.t(entry.value[0], entry.value[1])),
                selected: _role == entry.key,
                onSelected: _submitting
                    ? null
                    : (_) => setState(() => _role = entry.key),
              ),
          ],
        ),
        if (_role == 'cli') ...[
          const SizedBox(height: 10),
          Container(
            key: const ValueKey('add-bot-host-explainer'),
            width: double.infinity,
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: calloutBg,
              // Concentric: outer = inner (AppRadius.md controls) + padding + border.
              borderRadius: BorderRadius.circular(
                AppRadius.concentric(AppRadius.md, padding: 12),
              ),
              border: Border.all(color: calloutBorder),
            ),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Container(
                  width: 30,
                  height: 30,
                  decoration: BoxDecoration(
                    color: badgeBg,
                    borderRadius: BorderRadius.circular(AppRadius.xs),
                  ),
                  child: Icon(Icons.dns_rounded, size: 17, color: badgeFg),
                ),
                const SizedBox(width: 10),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Container(
                        key: const ValueKey('add-bot-auto-host-badge'),
                        padding: const EdgeInsets.symmetric(
                          horizontal: 8,
                          vertical: 2.5,
                        ),
                        decoration: BoxDecoration(
                          color: badgeBg,
                          borderRadius: BorderRadius.circular(
                            AppRadius.pill,
                          ),
                        ),
                        child: Text(
                          s.t('호스트 자동 등록', 'Auto-Host Registration'),
                          style: TextStyle(
                            fontSize: 11,
                            fontWeight: FontWeight.w700,
                            color: badgeFg,
                          ),
                        ),
                      ),
                      const SizedBox(height: 6),
                      Text(
                        s.t(
                          '별도 호스트 등록 없이 peers connect로 자동 연결',
                          'No Add-Host form needed — peers connect registers your host',
                        ),
                        style: TextStyle(
                          fontSize: 12.2,
                          height: 1.35,
                          fontWeight: FontWeight.w600,
                          color: theme.colorScheme.onSurface,
                        ),
                      ),
                      const SizedBox(height: 2),
                      Text(
                        s.t(
                          '하위 OpenBot · Hermes · CLI 봇이 해당 PC·서버 아래 자동으로 묶입니다.',
                          'Child OpenBot · Hermes · CLI bots attach automatically under that machine.',
                        ),
                        style: TextStyle(
                          fontSize: 11.5,
                          height: 1.35,
                          color: secondaryFg,
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ],
        if (_error != null) ...[
          const SizedBox(height: 10),
          Semantics(
            liveRegion: true,
            child: Text(
              _error!,
              style: TextStyle(fontSize: 12.5, color: errorColor),
            ),
          ),
        ],
        const SizedBox(height: 14),
        SizedBox(
          width: double.infinity,
          child: FilledButton(
            key: const ValueKey('add-bot-submit-btn'),
            style: FilledButton.styleFrom(
              minimumSize: const Size(48, 48),
              visualDensity: VisualDensity.standard,
              tapTargetSize: MaterialTapTargetSize.padded,
            ),
            onPressed: _submitting ? null : _submit,
            child: _submitting
                ? const SizedBox(
                    width: 16,
                    height: 16,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : Text(s.t('등록하고 연결 방법 보기', 'Register & Connect')),
          ),
        ),
      ],
    );
  }
}
