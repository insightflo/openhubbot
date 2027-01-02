part of '../peers_tab.dart';

class _EditableCliDaemonEntry {
  _EditableCliDaemonEntry({
    required this.id,
    required this.cli,
    required String alias,
    required String cwd,
    required this.enabled,
    required this.autoApprove,
    this.runtimeStatus = '',
  }) : aliasCtrl = TextEditingController(text: alias),
       cwdCtrl = TextEditingController(text: cwd),
       cwdFocus = FocusNode();

  final String id;
  final String cli;
  final TextEditingController aliasCtrl;
  final TextEditingController cwdCtrl;
  final FocusNode cwdFocus;
  bool enabled;
  bool autoApprove;
  final String runtimeStatus;

  Map<String, dynamic> toPayload() {
    final cleanAlias = aliasCtrl.text.trim().isNotEmpty
        ? aliasCtrl.text.trim()
        : cli;
    return <String, dynamic>{
      if (id.trim().isNotEmpty) 'agent_id': id.trim(),
      if (id.trim().isNotEmpty) 'id': id.trim(),
      'alias': cleanAlias,
      'name': cleanAlias,
      'cli': cli,
      'cwd': cwdCtrl.text.trim(),
      'enabled': enabled,
      'auto_approve': autoApprove,
    };
  }

  void dispose() {
    aliasCtrl.dispose();
    cwdCtrl.dispose();
    cwdFocus.dispose();
  }
}

class _HostCliDaemonSheet extends StatefulWidget {
  const _HostCliDaemonSheet({
    required this.controller,
    required this.host,
    required this.s,
  });

  final HubController controller;
  final PeerInfo host;
  final AppStrings s;

  @override
  State<_HostCliDaemonSheet> createState() => _HostCliDaemonSheetState();
}

class _HostCliDaemonSheetState extends State<_HostCliDaemonSheet> {
  static const List<String> _fallbackClis = [
    'claude',
    'codex',
    'gemini',
    'openbot',
  ];

  final List<_EditableCliDaemonEntry> _entries = [];
  bool _saving = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    final host = widget.host;
    final managed = host.hostCapabilities?.managedBots ?? const [];
    final runtimeByKey = <String, String>{};
    for (final m in managed) {
      final key = '${m.cli.toLowerCase()}::${m.displayName.toLowerCase()}';
      if (m.status.isNotEmpty) runtimeByKey[key] = m.status;
      if (m.id.isNotEmpty && m.status.isNotEmpty) runtimeByKey[m.id] = m.status;
    }

    final initial = host.desiredCliBots.isNotEmpty
        ? host.desiredCliBots
        : managed;
    for (final b in initial) {
      final key = '${b.cli.toLowerCase()}::${b.displayName.toLowerCase()}';
      final runtime = b.status.isNotEmpty
          ? b.status
          : (runtimeByKey[b.id] ?? runtimeByKey[key] ?? '');
      _entries.add(
        _EditableCliDaemonEntry(
          id: b.id,
          cli: b.cli.isNotEmpty ? b.cli : 'claude',
          alias: b.displayName,
          cwd: b.cwd,
          enabled: b.enabled,
          autoApprove: b.autoApprove,
          runtimeStatus: runtime,
        ),
      );
    }
  }

  @override
  void dispose() {
    for (final e in _entries) {
      e.dispose();
    }
    super.dispose();
  }

  void _registerCli(String cli, {String? label}) {
    final cleanCli = cli.trim();
    if (cleanCli.isEmpty) return;
    final baseName = (label != null && label.trim().isNotEmpty)
        ? label.trim()
        : cleanCli;
    final existingCount = _entries
        .where((e) => e.cli.toLowerCase() == cleanCli.toLowerCase())
        .length;
    final alias = existingCount == 0
        ? '$baseName-Daemon'
        : '$baseName-Daemon-${existingCount + 1}';
    setState(() {
      _error = null;
      _entries.add(
        _EditableCliDaemonEntry(
          id: '',
          cli: cleanCli,
          alias: alias,
          cwd: '~',
          enabled: true,
          autoApprove: false,
        ),
      );
    });
  }

  void _removeEntry(int index) {
    if (index < 0 || index >= _entries.length) return;
    setState(() {
      final removed = _entries.removeAt(index);
      removed.dispose();
    });
  }

  Future<void> _save() async {
    if (_saving) return;
    setState(() {
      _saving = true;
      _error = null;
    });
    final s = widget.s;
    try {
      final payload = _entries
          .map((e) => e.toPayload())
          .toList(growable: false);
      await widget.controller.updateHostCliBots(widget.host.id, payload);
      if (!mounted) return;
      final messenger = ScaffoldMessenger.maybeOf(context);
      Navigator.of(context).pop();
      messenger?.showSnackBar(
        SnackBar(
          content: Text(
            s.t(
              '${widget.host.label} CLI 데몬 설정(${payload.length}개)을 저장했습니다.',
              'Saved ${payload.length} CLI daemon(s) for ${widget.host.label}.',
            ),
          ),
        ),
      );
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _saving = false;
        _error = s.t('저장 실패: $e', 'Save failed: $e');
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.s;
    final host = widget.host;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final cs = Theme.of(context).colorScheme;
    final accentFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final mutedFg = isDark ? AppColors.darkSoft : AppColors.slateLightText;
    final borderCol = isDark ? AppColors.darkBorder : AppColors.lightBorder;
    final cardBg = isDark ? AppColors.darkCard : AppColors.lightBg;
    final amberFg = isDark ? const Color(0xFFFCD34D) : const Color(0xFF92400E);
    final roseFg = isDark ? AppColors.rose : AppColors.roseLightText;
    final runningFg = isDark ? AppColors.livePillText : const Color(0xFF065F46);
    final runningBg = isDark ? AppColors.livePillBg : const Color(0xFFECFDF5);

    final installedClis = host.hostCapabilities?.installedClis ?? const [];
    final bottomInset = MediaQuery.of(context).viewInsets.bottom;
    final maxHeight = MediaQuery.of(context).size.height * 0.90;

    return SafeArea(
      child: ConstrainedBox(
        constraints: BoxConstraints(maxHeight: maxHeight),
        child: Padding(
          padding: EdgeInsets.fromLTRB(16, 12, 16, bottomInset + 16),
          child: Column(
            key: const ValueKey('host-cli-daemon-sheet'),
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Icon(Icons.terminal_rounded, size: 20, color: accentFg),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Semantics(
                          header: true,
                          child: Text(
                            s.t(
                              '${host.label} · CLI 데몬 관리',
                              '${host.label} · Manage CLI Daemons',
                            ),
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                              fontSize: 16.5,
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                        ),
                        Text(
                          'ID: ${host.id} · ${host.isOnline ? s.t('온라인', 'ONLINE') : s.t('오프라인', 'OFFLINE')}',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: 11.5,
                            fontFamily: 'monospace',
                            color: mutedFg,
                          ),
                        ),
                      ],
                    ),
                  ),
                  Semantics(
                    button: true,
                    label: s.t('닫기', 'Close'),
                    child: IconButton(
                      key: const ValueKey('cli-daemon-close-btn'),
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
                  padding: const EdgeInsets.only(top: 12, bottom: 12),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        s.t(
                          '설치된 CLI (1탭 등록)',
                          'Installed CLIs (1-Tap Register)',
                        ),
                        style: const TextStyle(
                          fontSize: 13.5,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                      const SizedBox(height: 6),
                      if (installedClis.isEmpty) ...[
                        Text(
                          s.t(
                            '호스트가 설치된 CLI 목록을 아직 보고하지 않았습니다. 아래 기본 CLI를 1탭으로 추가할 수 있습니다.',
                            'This host has not reported installed CLIs yet. You can still 1-tap add common CLIs below.',
                          ),
                          style: TextStyle(
                            fontSize: 12,
                            height: 1.35,
                            color: mutedFg,
                          ),
                        ),
                        const SizedBox(height: 8),
                        Wrap(
                          spacing: 8,
                          runSpacing: 8,
                          children: [
                            for (final cli in _fallbackClis)
                              Semantics(
                                button: true,
                                label: s.t(
                                  '$cli 데몬 등록',
                                  'Register $cli daemon',
                                ),
                                child: Tooltip(
                                  message: s.t(
                                    '$cli CLI 데몬 추가',
                                    'Add $cli CLI daemon',
                                  ),
                                  child: OutlinedButton.icon(
                                    key: ValueKey('cli-daemon-register-$cli'),
                                    style: OutlinedButton.styleFrom(
                                      minimumSize: const Size(48, 48),
                                      visualDensity: VisualDensity.standard,
                                      tapTargetSize:
                                          MaterialTapTargetSize.padded,
                                    ),
                                    onPressed: _saving
                                        ? null
                                        : () => _registerCli(cli),
                                    icon: const Icon(
                                      Icons.add_rounded,
                                      size: 17,
                                    ),
                                    label: Text(cli),
                                  ),
                                ),
                              ),
                          ],
                        ),
                      ] else ...[
                        for (final cli in installedClis)
                          Container(
                            key: ValueKey('cli-installed-row-${cli.cli}'),
                            margin: const EdgeInsets.only(bottom: 8),
                            padding: const EdgeInsets.symmetric(
                              horizontal: 12,
                              vertical: 8,
                            ),
                            decoration: BoxDecoration(
                              color: cardBg,
                              borderRadius: BorderRadius.circular(AppRadius.sm),
                              border: Border.all(color: borderCol),
                            ),
                            child: Row(
                              children: [
                                Icon(
                                  Icons.terminal_outlined,
                                  size: 18,
                                  color: cli.available ? accentFg : mutedFg,
                                ),
                                const SizedBox(width: 10),
                                Expanded(
                                  child: Column(
                                    crossAxisAlignment:
                                        CrossAxisAlignment.start,
                                    children: [
                                      Text(
                                        cli.displayLabel,
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: const TextStyle(
                                          fontSize: 13.5,
                                          fontWeight: FontWeight.w700,
                                        ),
                                      ),
                                      if (cli.version.isNotEmpty ||
                                          cli.path.isNotEmpty)
                                        Text(
                                          [
                                            if (cli.version.isNotEmpty)
                                              cli.version,
                                            if (cli.path.isNotEmpty) cli.path,
                                          ].join(' · '),
                                          maxLines: 1,
                                          overflow: TextOverflow.ellipsis,
                                          style: TextStyle(
                                            fontSize: 11,
                                            fontFamily: 'monospace',
                                            color: mutedFg,
                                          ),
                                        ),
                                    ],
                                  ),
                                ),
                                const SizedBox(width: 8),
                                Semantics(
                                  button: true,
                                  label: s.t(
                                    '${cli.displayLabel} 등록',
                                    'Register ${cli.displayLabel}',
                                  ),
                                  child: Tooltip(
                                    message: s.t(
                                      '${cli.displayLabel} 1탭 등록',
                                      '1-tap register ${cli.displayLabel}',
                                    ),
                                    child: FilledButton.tonalIcon(
                                      key: ValueKey(
                                        'cli-daemon-register-${cli.cli}',
                                      ),
                                      style: FilledButton.styleFrom(
                                        minimumSize: const Size(48, 48),
                                        visualDensity: VisualDensity.standard,
                                        tapTargetSize:
                                            MaterialTapTargetSize.padded,
                                      ),
                                      onPressed: (_saving || !cli.available)
                                          ? null
                                          : () => _registerCli(
                                              cli.cli,
                                              label: cli.displayLabel,
                                            ),
                                      icon: Icon(
                                        cli.available
                                            ? Icons.add_rounded
                                            : Icons.block_rounded,
                                        size: 17,
                                      ),
                                      label: Text(
                                        cli.available
                                            ? s.t('등록', 'Register')
                                            : s.t('미설치', 'Not installed'),
                                      ),
                                    ),
                                  ),
                                ),
                              ],
                            ),
                          ),
                      ],
                      const SizedBox(height: 14),
                      Text(
                        s.t(
                          '관리 중인 CLI 봇 데몬 (${_entries.length})',
                          'Managed CLI Daemons (${_entries.length})',
                        ),
                        style: const TextStyle(
                          fontSize: 13.5,
                          fontWeight: FontWeight.w700,
                          fontFeatures: [FontFeature.tabularFigures()],
                        ),
                      ),
                      const SizedBox(height: 8),
                      if (_entries.isEmpty)
                        Container(
                          width: double.infinity,
                          padding: const EdgeInsets.all(14),
                          decoration: BoxDecoration(
                            color: cardBg,
                            borderRadius: BorderRadius.circular(AppRadius.sm),
                            border: Border.all(color: borderCol),
                          ),
                          child: Text(
                            s.t(
                              '등록된 CLI 데몬이 없습니다. 위에서 설치된 CLI의 [등록] 버튼을 눌러 추가하세요.',
                              'No CLI daemons configured yet. Tap Register on an installed CLI above to add one.',
                            ),
                            style: TextStyle(
                              fontSize: 12.5,
                              height: 1.4,
                              color: mutedFg,
                            ),
                          ),
                        )
                      else
                        for (var i = 0; i < _entries.length; i++)
                          () {
                            final item = _entries[i];
                            final isRunning =
                                item.runtimeStatus.toLowerCase() == 'running' ||
                                item.runtimeStatus.toLowerCase() == 'online';
                            return Container(
                              key: ValueKey('cli-daemon-bot-card-$i'),
                              margin: const EdgeInsets.only(bottom: 10),
                              padding: const EdgeInsets.all(12),
                              decoration: BoxDecoration(
                                color: cardBg,
                                // Concentric: outer = inner (AppRadius.md fields) + padding + border.
                                borderRadius: BorderRadius.circular(
                                  AppRadius.concentric(
                                    AppRadius.md,
                                    padding: 12,
                                  ),
                                ),
                                border: Border.all(color: borderCol),
                              ),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Row(
                                    children: [
                                      Expanded(
                                        child: Wrap(
                                          spacing: 6,
                                          runSpacing: 4,
                                          crossAxisAlignment:
                                              WrapCrossAlignment.center,
                                          children: [
                                            Text(
                                              item.aliasCtrl.text
                                                      .trim()
                                                      .isNotEmpty
                                                  ? item.aliasCtrl.text.trim()
                                                  : item.cli,
                                              style: const TextStyle(
                                                fontSize: 14,
                                                fontWeight: FontWeight.w700,
                                              ),
                                            ),
                                            Container(
                                              padding:
                                                  const EdgeInsets.symmetric(
                                                    horizontal: 7,
                                                    vertical: 2,
                                                  ),
                                              decoration: BoxDecoration(
                                                color: accentFg.withValues(
                                                  alpha: isDark ? 0.16 : 0.10,
                                                ),
                                                borderRadius:
                                                    BorderRadius.circular(999),
                                              ),
                                              child: Text(
                                                item.cli,
                                                style: TextStyle(
                                                  fontSize: 11,
                                                  fontFamily: 'monospace',
                                                  fontWeight: FontWeight.w700,
                                                  color: accentFg,
                                                ),
                                              ),
                                            ),
                                            if (item.runtimeStatus.isNotEmpty)
                                              Container(
                                                padding:
                                                    const EdgeInsets.symmetric(
                                                      horizontal: 7,
                                                      vertical: 2,
                                                    ),
                                                decoration: BoxDecoration(
                                                  color: isRunning
                                                      ? runningBg
                                                      : cs.surfaceContainerHighest,
                                                  borderRadius:
                                                      BorderRadius.circular(
                                                        AppRadius.pill,
                                                      ),
                                                ),
                                                child: Text(
                                                  item.runtimeStatus,
                                                  style: TextStyle(
                                                    fontSize: 10.5,
                                                    fontWeight: FontWeight.w700,
                                                    color: isRunning
                                                        ? runningFg
                                                        : mutedFg,
                                                  ),
                                                ),
                                              ),
                                          ],
                                        ),
                                      ),
                                      Semantics(
                                        toggled: item.enabled,
                                        label: s.t(
                                          '${item.cli} 데몬 활성화',
                                          'Enable ${item.cli} daemon',
                                        ),
                                        child: Switch(
                                          key: ValueKey(
                                            'cli-daemon-enabled-switch-$i',
                                          ),
                                          materialTapTargetSize:
                                              MaterialTapTargetSize.padded,
                                          value: item.enabled,
                                          onChanged: _saving
                                              ? null
                                              : (v) => setState(
                                                  () => item.enabled = v,
                                                ),
                                        ),
                                      ),
                                      Semantics(
                                        button: true,
                                        label: s.t('데몬 삭제', 'Remove daemon'),
                                        child: IconButton(
                                          key: ValueKey(
                                            'cli-daemon-remove-btn-$i',
                                          ),
                                          style: IconButton.styleFrom(
                                            minimumSize: const Size(48, 48),
                                            visualDensity:
                                                VisualDensity.standard,
                                            tapTargetSize:
                                                MaterialTapTargetSize.padded,
                                          ),
                                          tooltip: s.t('삭제', 'Remove'),
                                          icon: Icon(
                                            Icons.delete_outline_rounded,
                                            size: 18,
                                            color: roseFg,
                                          ),
                                          onPressed: _saving
                                              ? null
                                              : () => _removeEntry(i),
                                        ),
                                      ),
                                    ],
                                  ),
                                  const SizedBox(height: 8),
                                  TextField(
                                    key: ValueKey('cli-daemon-cwd-field-$i'),
                                    controller: item.cwdCtrl,
                                    focusNode: item.cwdFocus,
                                    enabled: !_saving,
                                    autocorrect: false,
                                    decoration: InputDecoration(
                                      isDense: true,
                                      labelText: s.t(
                                        '작업 디렉토리 (cwd)',
                                        'Working Directory (cwd)',
                                      ),
                                      hintText: '~/project',
                                    ),
                                  ),
                                  const SizedBox(height: 6),
                                  SwitchListTile(
                                    key: ValueKey(
                                      'cli-daemon-auto-approve-switch-$i',
                                    ),
                                    contentPadding: EdgeInsets.zero,
                                    title: Text(
                                      s.t(
                                        '권한 자동 승인 (auto_approve)',
                                        'Auto-approve permissions (auto_approve)',
                                      ),
                                      style: const TextStyle(
                                        fontSize: 13,
                                        fontWeight: FontWeight.w600,
                                      ),
                                    ),
                                    subtitle: Text(
                                      s.t(
                                        '기본값은 꺼짐(안전)입니다. 신뢰된 저장소에서만 켜세요.',
                                        'Off by default for safety. Enable only in trusted repos.',
                                      ),
                                      style: TextStyle(
                                        fontSize: 11.5,
                                        color: item.autoApprove
                                            ? amberFg
                                            : mutedFg,
                                      ),
                                    ),
                                    value: item.autoApprove,
                                    onChanged: _saving
                                        ? null
                                        : (v) => setState(
                                            () => item.autoApprove = v,
                                          ),
                                  ),
                                ],
                              ),
                            );
                          }(),
                      if (_error != null) ...[
                        const SizedBox(height: 8),
                        Semantics(
                          liveRegion: true,
                          child: Text(
                            _error!,
                            key: const ValueKey('cli-daemon-error-text'),
                            style: TextStyle(
                              fontSize: 12.5,
                              fontWeight: FontWeight.w600,
                              color: roseFg,
                            ),
                          ),
                        ),
                      ],
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 8),
              Semantics(
                button: true,
                label: s.t('CLI 데몬 설정 저장', 'Save CLI Daemons'),
                child: Tooltip(
                  message: s.t('호스트에 변경사항 저장', 'Save changes to host'),
                  child: FilledButton.icon(
                    key: const ValueKey('cli-daemon-save-btn'),
                    style: FilledButton.styleFrom(
                      minimumSize: const Size(48, 48),
                      visualDensity: VisualDensity.standard,
                      tapTargetSize: MaterialTapTargetSize.padded,
                    ),
                    onPressed: _saving ? null : _save,
                    icon: _saving
                        ? const SizedBox(
                            width: 16,
                            height: 16,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : const Icon(Icons.save_outlined, size: 18),
                    label: Text(s.t('CLI 데몬 설정 저장', 'Save CLI Daemons')),
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// Dedicated StatefulWidget owning the 12-second hub-token auto-remask timer
/// for the PC/server launcher command inside the Connect modal sheet.
///
/// The timer starts ONLY when the user explicitly toggles
/// `connect-pc-include-token-switch` from OFF -> ON (or taps "Show again"),
/// and is ALWAYS cancelled in [dispose] so closing the sheet never leaks a
/// pending timer or invokes `setState` after unmount.
class _ConnectPcCommandSection extends StatefulWidget {
  const _ConnectPcCommandSection({
    required this.s,
    required this.controller,
    required this.selectedCli,
    required this.peerLabel,
    required this.hasToken,
    this.headless = false,
    required this.initialIncludeToken,
    required this.onIncludeTokenChanged,
    required this.onCopyCommand,
  });

  final AppStrings s;
  final HubController controller;
  final String selectedCli;
  final String peerLabel;
  final bool hasToken;
  final bool headless;
  final bool initialIncludeToken;
  final ValueChanged<bool> onIncludeTokenChanged;
  final ValueChanged<String> onCopyCommand;

  @override
  State<_ConnectPcCommandSection> createState() =>
      _ConnectPcCommandSectionState();
}

class _ConnectPcCommandSectionState extends State<_ConnectPcCommandSection> {
  static const Duration _kAutoRemaskDuration = Duration(seconds: 12);

  late bool _includeHubToken;
  bool _autoRemasked = false;
  Timer? _remaskTimer;

  @override
  void initState() {
    super.initState();
    _includeHubToken = widget.initialIncludeToken;
  }

  @override
  void dispose() {
    _remaskTimer?.cancel();
    _remaskTimer = null;
    super.dispose();
  }

  void _startRemaskTimer() {
    _remaskTimer?.cancel();
    _remaskTimer = Timer(_kAutoRemaskDuration, () {
      if (!mounted) return;
      setState(() {
        _includeHubToken = false;
        _autoRemasked = true;
      });
      widget.onIncludeTokenChanged(false);
    });
  }

  void _handleTokenSwitchChanged(bool next) {
    final wasOff = !_includeHubToken;
    if (!next) {
      _remaskTimer?.cancel();
      _remaskTimer = null;
      setState(() {
        _includeHubToken = false;
        _autoRemasked = false;
      });
      widget.onIncludeTokenChanged(false);
      return;
    }
    if (wasOff) {
      _startRemaskTimer();
    }
    setState(() {
      _includeHubToken = true;
      _autoRemasked = false;
    });
    widget.onIncludeTokenChanged(true);
  }

  void _revealTokenAgain() {
    _startRemaskTimer();
    setState(() {
      _includeHubToken = true;
      _autoRemasked = false;
    });
    widget.onIncludeTokenChanged(true);
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.s;
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final monoAccent = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final subtleFg = isDark ? AppColors.darkSoft : AppColors.slateLightText;
    final remaskBg = isDark
        ? AppColors.darkBorderSubtle
        : const Color(0xFFF1F5F9);
    final remaskBorder = isDark ? AppColors.darkBorder : AppColors.lightBorder;
    final timerActive = _includeHubToken && (_remaskTimer?.isActive ?? false);

    final cliLauncher = widget.controller.buildPcLauncherCommand(
      cli: widget.selectedCli,
      peerLabel: widget.peerLabel,
      includeToken: _includeHubToken,
      headless: widget.headless,
    );

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (widget.hasToken)
          Padding(
            padding: const EdgeInsets.only(bottom: 4),
            child: Row(
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        _includeHubToken
                            ? s.t('허브 토큰 자동 포함', 'Include hub token')
                            : s.t(
                                '허브 토큰 자동 포함 (<YOUR_HUB_TOKEN> 표시)',
                                'Include hub token (using <YOUR_HUB_TOKEN>)',
                              ),
                        style: const TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      if (timerActive)
                        Text(
                          s.t(
                            '보안을 위해 12초 후 자동 마스킹됩니다.',
                            'Auto-masks after 12s for safety.',
                          ),
                          style: TextStyle(fontSize: 11, color: subtleFg),
                        ),
                    ],
                  ),
                ),
                Switch(
                  key: const ValueKey('connect-pc-include-token-switch'),
                  materialTapTargetSize: MaterialTapTargetSize.padded,
                  value: _includeHubToken,
                  onChanged: _handleTokenSwitchChanged,
                ),
              ],
            ),
          ),
        if (widget.hasToken && _autoRemasked) ...[
          Semantics(
            liveRegion: true,
            child: Container(
              key: const ValueKey('connect-pc-remask-notice'),
              width: double.infinity,
              margin: const EdgeInsets.only(bottom: 6),
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
              decoration: BoxDecoration(
                color: remaskBg,
                borderRadius: BorderRadius.circular(AppRadius.sm),
                border: Border.all(color: remaskBorder),
              ),
              child: Wrap(
                spacing: 8,
                runSpacing: 6,
                crossAxisAlignment: WrapCrossAlignment.center,
                alignment: WrapAlignment.spaceBetween,
                children: [
                  Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(
                        Icons.visibility_off_outlined,
                        size: 16,
                        color: subtleFg,
                      ),
                      const SizedBox(width: 6),
                      Flexible(
                        child: Text(
                          s.t(
                            '12초가 지나 허브 토큰을 자동 마스킹했습니다.',
                            'Hub token auto-masked after 12s.',
                          ),
                          style: TextStyle(
                            fontSize: 11.5,
                            fontWeight: FontWeight.w500,
                            color: theme.colorScheme.onSurface,
                          ),
                        ),
                      ),
                    ],
                  ),
                  OutlinedButton.icon(
                    key: const ValueKey('connect-pc-remask-reveal-btn'),
                    style: OutlinedButton.styleFrom(
                      minimumSize: const Size(48, 48),
                      visualDensity: VisualDensity.standard,
                      tapTargetSize: MaterialTapTargetSize.padded,
                      foregroundColor: monoAccent,
                      side: BorderSide(color: monoAccent),
                    ),
                    onPressed: _revealTokenAgain,
                    icon: const Icon(Icons.visibility_outlined, size: 16),
                    label: Text(s.t('다시 표시', 'Show again')),
                  ),
                ],
              ),
            ),
          ),
        ],
        Container(
          width: double.infinity,
          constraints: const BoxConstraints(maxHeight: 96),
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
          decoration: BoxDecoration(
            color: isDark ? AppColors.darkPanel : AppColors.lightBg,
            borderRadius: BorderRadius.circular(AppRadius.sm),
            border: Border.all(
              color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
            ),
          ),
          child: SingleChildScrollView(
            child: SelectableText(
              cliLauncher,
              key: const ValueKey('connect-cli-bot-command'),
              style: TextStyle(
                fontFamily: 'monospace',
                fontSize: 10.5,
                height: 1.35,
                color: monoAccent,
              ),
            ),
          ),
        ),
        const SizedBox(height: 6),
        SizedBox(
          width: double.infinity,
          child: FilledButton.icon(
            key: const ValueKey('connect-cli-bot-copy-btn'),
            style: FilledButton.styleFrom(
              minimumSize: const Size(48, 48),
              visualDensity: VisualDensity.standard,
              tapTargetSize: MaterialTapTargetSize.padded,
            ),
            onPressed: () => widget.onCopyCommand(cliLauncher),
            icon: const Icon(Icons.copy, size: 16),
            label: Text(s.t('실행 명령 복사', 'Copy launcher command')),
          ),
        ),
      ],
    );
  }
}

const Map<String, String> _kConnectCliOptions = <String, String>{
  'openbot': 'OpenBot',
  'hermes': 'Hermes',
  'herdr': 'Herdr (실시간 터미널)',
  'auto': 'Auto',
  'claude': 'Claude',
  'codex': 'Codex',
  'gemini': 'Gemini',
  'agy': 'agy',
  'pi': 'Pi',
  'opencode': 'OpenCode',
  'grok': 'Grok (Headless)',
};

const String _kHermesPrereqCommands =
    'hermes config set API_SERVER_ENABLED true\n'
    'hermes config set API_SERVER_KEY "\$(openssl rand -hex 32)"\n'
    'hermes gateway restart';

const Set<String> _kSingleCliRoles = <String>{
  'cli',
  'peers',
  'codex',
  'gemini',
  'agy',
  'pi',
  'opencode',
};

const Set<String> _kNonCliServiceAdapters = <String>{
  'web',
  'api',
  'webhook',
};

bool _isCliClientAdapter(String rawAdapter) {
  final adapter = rawAdapter.trim().toLowerCase();
  if (adapter.isEmpty) return false;
  return adapter == 'peers' ||
      adapter.startsWith('peers-') ||
      adapter == 'cli_bridge.py';
}

bool _isHostKindPeer(PeerInfo peer) {
  final kind = (peer.kind ?? '').trim().toLowerCase();
  return peer.isHost || kind == 'openbot-host' || kind == 'hermes-host';
}

/// Returns true only for standalone non-host single CLI peers compatible with
/// `cli_sse` one-time pairing (`POST /api/peers/:id/pairing`).
///
/// Explicitly excludes host peers (`openbot-host`/`hermes-host`), host-owned
/// child peers (`kind == 'openbot'` or non-empty `hostId`), humans, HubBot,
/// and non-CLI peer types (`mcp`, `web`, `api`, `webhook`, `claude`, `cursor`,
/// `pickle`, `bui`, `appbot`, `muse`, `grokbot`, `cloud`, `openbot`, `hermes`).
bool isSingleCliCompatiblePeer(PeerInfo peer) {
  if (peer.isHuman || _isHostKindPeer(peer) || _isHubBotPeer(peer)) {
    return false;
  }
  if ((peer.hostId ?? '').trim().isNotEmpty) {
    return false;
  }
  final kind = (peer.kind ?? '').trim().toLowerCase();
  if (kind.isNotEmpty && kind != 'peer' && kind != 'service') {
    return false;
  }
  final serviceAdapter = (peer.serviceAdapter ?? '').trim().toLowerCase();
  if (_kNonCliServiceAdapters.contains(serviceAdapter)) {
    return false;
  }
  final role = (peer.role ?? '').trim().toLowerCase();
  if (role.isNotEmpty && !_kSingleCliRoles.contains(role)) {
    return false;
  }
  final provider = (peer.serviceProvider ?? '').trim().toLowerCase();
  if (provider.isNotEmpty && !_kSingleCliRoles.contains(provider)) {
    return false;
  }
  final clientAdapter = (peer.clientAdapter ?? '').trim().toLowerCase();
  if (clientAdapter.isNotEmpty && !_isCliClientAdapter(clientAdapter)) {
    return false;
  }
  return _kSingleCliRoles.contains(role) ||
      _kSingleCliRoles.contains(provider) ||
      _isCliClientAdapter(clientAdapter);
}

/// Returns true only when [peer] is a single-CLI-compatible peer that is
/// currently offline AND has positive never-connected evidence (no client
/// adapter/version, not cloud-connected, no activity/update history, and
/// non-empty `registeredAt` matching non-empty `lastSeen`).
bool isNeverConnectedPendingCliPeer(PeerInfo peer) {
  if (!isSingleCliCompatiblePeer(peer)) {
    return false;
  }
  if (peer.status.trim().toLowerCase() != 'offline') {
    return false;
  }
  if ((peer.clientAdapter ?? '').trim().isNotEmpty) {
    return false;
  }
  if ((peer.clientVersion ?? '').trim().isNotEmpty) {
    return false;
  }
  if (peer.cloudConnected) {
    return false;
  }
  if ((peer.activityUpdatedAt ?? '').trim().isNotEmpty) {
    return false;
  }
  if ((peer.remoteUpdateStatus ?? '').trim().isNotEmpty) {
    return false;
  }
  final registeredAt = (peer.registeredAt ?? '').trim();
  final lastSeen = (peer.lastSeen ?? '').trim();
  if (registeredAt.isEmpty || lastSeen.isEmpty || registeredAt != lastSeen) {
    return false;
  }
  return true;
}

/// Wraps PC/CLI connection steps in `_showMcpConfigSheet`.
///
/// For single-CLI-compatible peers on a token-protected hub, renders the
/// scoped 1-time pairing reissue section as the primary default and hides the
/// legacy `buildPcLauncherCommand` (which can include `HUB_TOKEN`) inside a
/// collapsed host/advanced tile with an explicit own-computer warning.
/// Non-CLI peers (MCP/web/Claude/OpenBot/etc.) and host peers never receive
/// the `cli_sse` one-time CLI pairing reissue card.
class _PcConnectModeBody extends StatelessWidget {
  const _PcConnectModeBody({
    required this.s,
    required this.controller,
    required this.peer,
    required this.hasToken,
    required this.legacyContent,
  });

  final AppStrings s;
  final HubController controller;
  final PeerInfo peer;
  final bool hasToken;
  final Widget legacyContent;

  @override
  Widget build(BuildContext context) {
    final isHost = _isHostKindPeer(peer);
    final supportsOneTimeCli = isSingleCliCompatiblePeer(peer);
    if (!hasToken || !supportsOneTimeCli) {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (hasToken && isHost) ...[
            const SizedBox(height: 8),
            _OwnComputerTokenNotice(s: s),
          ],
          legacyContent,
        ],
      );
    }

    final theme = Theme.of(context);
    final warningColor = AppColors.amberTextFor(theme.brightness);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const SizedBox(height: 8),
        _OneTimePeerReconnectSection(
          s: s,
          controller: controller,
          peer: peer,
        ),
        const SizedBox(height: 10),
        ExpansionTile(
          key: const ValueKey('connect-pc-legacy-host-tile'),
          tilePadding: EdgeInsets.zero,
          childrenPadding: const EdgeInsets.only(bottom: 8),
          initiallyExpanded: false,
          title: Text(
            s.t(
              '고급 · 호스트/직접 실행 명령 (OpenBot · Hermes)',
              'Advanced · Host / Direct Launcher (OpenBot · Hermes)',
            ),
            style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700),
          ),
          subtitle: Text(
            s.t(
              '본인만 쓰는 컴퓨터에서만 사용하세요. 허브 전체 토큰이 포함될 수 있습니다.',
              'Use only on a computer that is yours alone. May include the hub token.',
            ),
            style: TextStyle(
              fontSize: 11.5,
              height: 1.35,
              color: warningColor,
            ),
          ),
          children: [
            _OwnComputerTokenNotice(s: s),
            const SizedBox(height: 4),
            legacyContent,
          ],
        ),
      ],
    );
  }
}

class _OwnComputerTokenNotice extends StatelessWidget {
  const _OwnComputerTokenNotice({required this.s});

  final AppStrings s;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Semantics(
      liveRegion: true,
      child: Text(
        s.t(
          '본인만 쓰는 컴퓨터에서만 실행하세요. 호스트 실행 명령에는 허브 전체 토큰이 포함될 수 있습니다.',
          'Run only on a computer that is yours alone. Host launcher commands may include the hub token.',
        ),
        key: const ValueKey('connect-pc-own-computer-notice'),
        style: TextStyle(
          fontSize: 12,
          height: 1.4,
          fontWeight: FontWeight.w600,
          color: AppColors.amberTextFor(theme.brightness),
        ),
      ),
    );
  }
}

/// Primary 1-time scoped pairing command issuer/reissuer for an existing
/// single CLI peer (`POST /api/peers/:id/pairing` with `reconnect: true`).
class _OneTimePeerReconnectSection extends StatefulWidget {
  const _OneTimePeerReconnectSection({
    required this.s,
    required this.controller,
    required this.peer,
  });

  final AppStrings s;
  final HubController controller;
  final PeerInfo peer;

  @override
  State<_OneTimePeerReconnectSection> createState() =>
      _OneTimePeerReconnectSectionState();
}

class _OneTimePeerReconnectSectionState
    extends State<_OneTimePeerReconnectSection> {
  ({String command, int minutes})? _once;
  bool _busy = false;
  bool _copied = false;
  String? _error;

  Future<void> _reissue() async {
    if (_busy) return;
    final s = widget.s;
    setState(() {
      _busy = true;
      _error = null;
      _copied = false;
    });
    try {
      final result = await widget.controller.createConnectCommand(
        widget.peer.id,
        adapterKind: 'cli_sse',
        lang: s.languageCode,
        reconnect: true,
      );
      if (!mounted) return;
      setState(() {
        _busy = false;
        _once = result;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = s.t(
          '1회용 연결 명령을 발급하지 못했어요: $e',
          'Could not issue a one-time command: $e',
        );
      });
    }
  }

  Future<void> _copyCommand() async {
    final command = _once?.command;
    if (command == null || command.isEmpty) return;
    final s = widget.s;
    await Clipboard.setData(ClipboardData(text: command));
    if (!mounted) return;
    setState(() => _copied = true);
    ScaffoldMessenger.maybeOf(context)
      ?..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(s.t('복사했어요', 'Copied')),
        ),
      );
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.s;
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final monoAccent = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final mutedFg = theme.colorScheme.onSurface.withValues(alpha: 0.72);
    final errorColor = isDark
        ? const Color(0xFFFDA4AF)
        : AppColors.roseLightText;
    final cardBg = isDark ? AppColors.darkPanel : const Color(0xFFF0FDFA);
    final cardBorder = isDark
        ? AppColors.primaryBorder
        : const Color(0xFF0F766E).withValues(alpha: 0.45);
    final once = _once;

    return Container(
      key: const ValueKey('connect-pc-onetime-card'),
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: cardBg,
        borderRadius: BorderRadius.circular(AppRadius.sm),
        border: Border.all(color: cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Semantics(
            header: true,
            child: Text(
              s.t(
                '1회용 연결 명령 (30분 유효 · 허브 토큰 미포함)',
                'One-time connect command (30 min · no hub token)',
              ),
              style: const TextStyle(
                fontSize: 13.5,
                height: 1.35,
                fontWeight: FontWeight.w700,
              ),
            ),
          ),
          const SizedBox(height: 4),
          Text(
            s.t(
              '기존 봇(${widget.peer.label}) ID를 그대로 재연결합니다. 허브 전체 토큰은 넣지 않아요.',
              'Reconnects the existing bot (${widget.peer.label}) using its own ID. Never includes the hub token.',
            ),
            style: TextStyle(fontSize: 12, height: 1.4, color: mutedFg),
          ),
          const SizedBox(height: 10),
          if (once == null) ...[
            FilledButton.icon(
              key: const ValueKey('reissue-onetime-command-btn'),
              style: FilledButton.styleFrom(
                minimumSize: const Size(48, 48),
                visualDensity: VisualDensity.standard,
                tapTargetSize: MaterialTapTargetSize.padded,
              ),
              onPressed: _busy ? null : _reissue,
              icon: _busy
                  ? const SizedBox(
                      width: 16,
                      height: 16,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.vpn_key_outlined, size: 17),
              label: Text(
                s.t(
                  '1회용 연결 명령 발급 · 재발급',
                  'Issue / Reissue one-time command',
                ),
                textAlign: TextAlign.center,
              ),
            ),
          ] else ...[
            Container(
              width: double.infinity,
              constraints: const BoxConstraints(maxHeight: 112),
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
              decoration: BoxDecoration(
                color: isDark ? AppColors.darkBg : AppColors.lightBg,
                borderRadius: BorderRadius.circular(AppRadius.xs),
                border: Border.all(
                  color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
                ),
              ),
              child: SingleChildScrollView(
                child: SelectableText(
                  once.command,
                  key: const ValueKey('onetime-command-text'),
                  style: TextStyle(
                    fontFamily: 'monospace',
                    fontSize: 10.5,
                    height: 1.35,
                    color: monoAccent,
                  ),
                ),
              ),
            ),
            const SizedBox(height: 6),
            Text(
              s.t(
                '${once.minutes}분 안에 컴퓨터 한 대에서만 쓸 수 있어요. 허브 토큰은 포함되지 않습니다.',
                'Works once on one computer within ${once.minutes} minutes. Hub token is never included.',
              ),
              style: TextStyle(fontSize: 11.5, height: 1.35, color: mutedFg),
            ),
            const SizedBox(height: 10),
            FilledButton.icon(
              key: const ValueKey('copy-onetime-command-btn'),
              style: FilledButton.styleFrom(
                minimumSize: const Size(48, 48),
                visualDensity: VisualDensity.standard,
                tapTargetSize: MaterialTapTargetSize.padded,
              ),
              onPressed: _busy ? null : _copyCommand,
              icon: Icon(
                _copied ? Icons.check_rounded : Icons.copy_rounded,
                size: 17,
              ),
              label: Text(
                _copied
                    ? s.t('복사했어요', 'Copied')
                    : s.t('1회용 연결 명령 복사', 'Copy one-time command'),
                textAlign: TextAlign.center,
              ),
            ),
            const SizedBox(height: 6),
            OutlinedButton.icon(
              key: const ValueKey('reissue-onetime-command-btn'),
              style: OutlinedButton.styleFrom(
                minimumSize: const Size(48, 48),
                visualDensity: VisualDensity.standard,
                tapTargetSize: MaterialTapTargetSize.padded,
              ),
              onPressed: _busy ? null : _reissue,
              icon: _busy
                  ? const SizedBox(
                      width: 16,
                      height: 16,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.refresh_rounded, size: 17),
              label: Text(
                s.t('새 1회용 명령 다시 발급', 'Reissue new one-time command'),
                textAlign: TextAlign.center,
              ),
            ),
          ],
          if (_error != null) ...[
            const SizedBox(height: 8),
            Semantics(
              liveRegion: true,
              child: Text(
                _error!,
                key: const ValueKey('onetime-command-error'),
                style: TextStyle(fontSize: 12, color: errorColor),
              ),
            ),
          ],
        ],
      ),
    );
  }
}
