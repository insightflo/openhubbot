import 'dart:async';
import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:url_launcher/url_launcher.dart';

import '../l10n/app_strings.dart';
import '../models/hub_models.dart';
import '../models/workspace_route.dart';
import '../services/hub_api_client.dart';
import '../services/notification_service.dart';
import '../state/hub_controller.dart';
import '../theme/app_theme.dart';
import '../widgets/app_sheet.dart';
import '../widgets/hub_auth_sheet.dart';
import '../widgets/kubai_icon.dart';
import '../widgets/kubai_menu.dart';
import '../widgets/post_auth_connect_dialog.dart';
import 'board_tab.dart';
import 'chat_room_screen.dart';
import 'chats_tab.dart';
import 'hubs_tab.dart';
import 'manage_tab.dart';

const String kCommandRecentPrefKey = 'peers_bridge.cmdRecent';
const double kTabletRailBreakpoint = 840.0;

class HomeShell extends StatefulWidget {
  const HomeShell({
    super.key,
    required this.controller,
    this.launcher,
    this.isPlayStoreBuild,
    this.initialTabIndex,
  });

  final HubController controller;
  final UrlLauncher? launcher;
  final bool? isPlayStoreBuild;
  final int? initialTabIndex;

  @override
  State<HomeShell> createState() => _HomeShellState();
}

class _HomeShellState extends State<HomeShell> {
  int _tabIndex = 0;
  int _manageSegment = 0;
  bool _hasExplicitTabOverride = false;
  bool _appliedPersistedDefaultTab = false;
  StreamSubscription<String>? _localNotifSub;
  StreamSubscription<String>? _bgNotifSub;
  final ValueNotifier<BoardNavigationIntent?> _boardNavigationIntent =
      ValueNotifier<BoardNavigationIntent?>(null);
  int? _pendingApprovalObjectId;
  final Set<int> _approvalObjectFetchesInFlight = <int>{};
  List<HumanApproval> _lastSeenApprovals = const <HumanApproval>[];
  HubConnectionState? _lastConnectionState;
  String? _lastActiveHubId;

  @override
  void initState() {
    super.initState();
    _lastSeenApprovals = widget.controller.approvals;
    _lastConnectionState = widget.controller.connectionState;
    _lastActiveHubId = widget.controller.activeHub?.id;
    widget.controller.addListener(_onControllerApprovalLinkStateChanged);
    if (widget.initialTabIndex != null) {
      _tabIndex = widget.initialTabIndex!.clamp(0, 2);
      _hasExplicitTabOverride = true;
      _appliedPersistedDefaultTab = true;
    } else if (widget.controller.initialized) {
      _tabIndex = widget.controller.defaultTabIndex.clamp(0, 2);
      _appliedPersistedDefaultTab = true;
    } else {
      _tabIndex = widget.controller.defaultTabIndex.clamp(0, 2);
      widget.controller.addListener(_onControllerUpdatedForDefaultTab);
    }
    _localNotifSub = NotificationService.instance.onNotificationTap.listen(
      _handleNotificationPayload,
    );
    _bgNotifSub = widget.controller.onBackgroundNotificationTap.listen(
      _handleNotificationPayload,
    );
    WidgetsBinding.instance.addPostFrameCallback((_) {
      unawaited(_consumePendingNotificationLaunches());
    });
  }

  void _dismissKeyboard() {
    FocusManager.instance.primaryFocus?.unfocus();
    unawaited(
      SystemChannels.textInput
          .invokeMethod<void>('TextInput.hide')
          .catchError((_) {}),
    );
  }

  void _selectTab(
    int index, {
    bool explicitOverride = true,
    int? manageSegment,
  }) {
    final next = index.clamp(0, 2);
    if (next != _tabIndex) _pendingApprovalObjectId = null;
    _dismissKeyboard();
    if (explicitOverride) {
      _hasExplicitTabOverride = true;
    }
    if (!mounted) return;
    setState(() {
      _tabIndex = next;
      if (manageSegment != null) {
        _manageSegment = manageSegment.clamp(0, 1);
      }
    });
  }

  void _onControllerUpdatedForDefaultTab() {
    if (_appliedPersistedDefaultTab || _hasExplicitTabOverride) {
      widget.controller.removeListener(_onControllerUpdatedForDefaultTab);
      return;
    }
    if (!widget.controller.initialized) return;
    _appliedPersistedDefaultTab = true;
    widget.controller.removeListener(_onControllerUpdatedForDefaultTab);
    final nextTab = widget.controller.defaultTabIndex.clamp(0, 2);
    if (mounted && nextTab != _tabIndex) {
      _selectTab(nextTab, explicitOverride: false);
    }
  }

  HumanApproval? _findApprovalById(
    int objectId, [
    Iterable<HumanApproval>? rows,
  ]) {
    for (final approval in rows ?? widget.controller.approvals) {
      if (approval.id == objectId) return approval;
    }
    return null;
  }

  void _openApprovalContext(HumanApproval approval) {
    final sourceRoom = approval.sourceRoomId.trim();
    final roomId = sourceRoom.isNotEmpty
        ? sourceRoom
        : 'direct:${approval.requesterId}';
    // Deliberately no decideApproval call: object links only expose read-only
    // context and must never execute an approval decision.
    _openRoomLink(roomId, jumpMessageId: approval.sourceMessageId);
  }

  Future<void> _resolveApprovalObjectLink(int objectId) async {
    if (_approvalObjectFetchesInFlight.contains(objectId)) return;
    _approvalObjectFetchesInFlight.add(objectId);
    try {
      final fetched = await widget.controller.refreshApprovals();
      if (!mounted || _pendingApprovalObjectId != objectId) return;
      final approval =
          _findApprovalById(objectId, fetched) ?? _findApprovalById(objectId);
      if (approval == null) return;
      _pendingApprovalObjectId = null;
      _openApprovalContext(approval);
    } catch (_) {
      // Keep the object link pending so a later snapshot or approvals refresh
      // can resolve it without turning the deep link into a decision.
    } finally {
      _approvalObjectFetchesInFlight.remove(objectId);
    }
  }

  void _openApprovalObjectLink(int objectId) {
    final approval = _findApprovalById(objectId);
    if (approval != null) {
      _pendingApprovalObjectId = null;
      _openApprovalContext(approval);
      return;
    }
    _pendingApprovalObjectId = objectId;
    unawaited(_resolveApprovalObjectLink(objectId));
  }

  void _onControllerApprovalLinkStateChanged() {
    final activeHubId = widget.controller.activeHub?.id;
    if (activeHubId != _lastActiveHubId) {
      _lastActiveHubId = activeHubId;
      _pendingApprovalObjectId = null;
    }
    final connectionState = widget.controller.connectionState;
    final becameLive =
        connectionState == HubConnectionState.live &&
        _lastConnectionState != HubConnectionState.live;
    _lastConnectionState = connectionState;

    final approvals = widget.controller.approvals;
    if (!identical(approvals, _lastSeenApprovals)) {
      _lastSeenApprovals = approvals;
    }
    final pendingId = _pendingApprovalObjectId;
    if (!mounted || pendingId == null) return;

    final approval = _findApprovalById(pendingId);
    if (approval != null) {
      _pendingApprovalObjectId = null;
      _openApprovalContext(approval);
      return;
    }
    if (becameLive && !_approvalObjectFetchesInFlight.contains(pendingId)) {
      unawaited(_resolveApprovalObjectLink(pendingId));
    }
  }

  @override
  void didUpdateWidget(covariant HomeShell oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.controller != widget.controller) {
      oldWidget.controller.removeListener(_onControllerUpdatedForDefaultTab);
      oldWidget.controller.removeListener(
        _onControllerApprovalLinkStateChanged,
      );
      widget.controller.addListener(_onControllerApprovalLinkStateChanged);
      _lastSeenApprovals = widget.controller.approvals;
      _lastConnectionState = widget.controller.connectionState;
      _lastActiveHubId = widget.controller.activeHub?.id;
      if (!_appliedPersistedDefaultTab && !_hasExplicitTabOverride) {
        if (widget.controller.initialized) {
          _appliedPersistedDefaultTab = true;
          final nextTab = widget.controller.defaultTabIndex.clamp(0, 2);
          if (nextTab != _tabIndex) {
            _dismissKeyboard();
            _tabIndex = nextTab;
          }
        } else {
          widget.controller.addListener(_onControllerUpdatedForDefaultTab);
        }
      }
    }
  }

  @override
  void dispose() {
    widget.controller.removeListener(_onControllerUpdatedForDefaultTab);
    widget.controller.removeListener(_onControllerApprovalLinkStateChanged);
    _localNotifSub?.cancel();
    _bgNotifSub?.cancel();
    _boardNavigationIntent.dispose();
    super.dispose();
  }

  Future<void> _consumePendingNotificationLaunches() async {
    final localPayload = NotificationService.instance.consumePendingPayload();
    if (localPayload != null && localPayload.isNotEmpty) {
      _handleNotificationPayload(localPayload);
      return;
    }
    final bgPayload = await widget.controller
        .consumePendingBackgroundNotificationPayload();
    if (mounted && bgPayload != null && bgPayload.isNotEmpty) {
      _handleNotificationPayload(bgPayload);
    }
  }

  void _openRoomLink(String roomId, {int? jumpMessageId}) {
    _pendingApprovalObjectId = null;
    final normalized = roomId.trim();
    if (normalized.isEmpty) return;
    if (widget.controller.currentlyOpenRoomId == normalized) {
      return;
    }
    if (jumpMessageId != null && jumpMessageId > 0) {
      widget.controller.setPendingJumpMessage(normalized, jumpMessageId);
    }
    _selectTab(0);
    final nav = Navigator.of(context);
    nav.popUntil((route) => route.isFirst);
    nav.push(
      MaterialPageRoute<void>(
        builder: (_) =>
            ChatRoomScreen(controller: widget.controller, roomId: normalized),
      ),
    );
  }

  /// Opens a strict in-app workspace fragment without ever treating malformed
  /// input as a room id. Object links resolve through [BoardNavigationIntent];
  /// approval links are read-only context jumps to their source conversation.
  void _openWorkspaceRoute(WorkspaceRoute route) {
    _pendingApprovalObjectId = null;
    final nav = Navigator.of(context);
    switch (route.type) {
      case WorkspaceRouteType.board:
        nav.popUntil((r) => r.isFirst);
        _selectTab(1);
        _boardNavigationIntent.value = BoardNavigationIntent(
          status: route.status,
          priority: route.priority,
          assignee: route.assignee,
          query: route.query,
          sort: route.sort,
          view: route.view,
        );
      case WorkspaceRouteType.schedule:
        nav.popUntil((r) => r.isFirst);
        _selectTab(1);
        _boardNavigationIntent.value = BoardNavigationIntent(
          openScheduleMode: true,
          query: route.query,
          view: route.view,
          scheduleDate: route.date,
          scheduleBotId: route.botId,
          scheduleStatus: route.status,
          scheduleId: route.scheduleId,
        );
      case WorkspaceRouteType.room:
        final roomId = route.roomId;
        if (roomId != null) _openRoomLink(roomId);
      case WorkspaceRouteType.object:
        final objectId = route.objectId;
        if (objectId == null) return;
        switch (route.objectType) {
          case WorkspaceObjectType.task:
            nav.popUntil((r) => r.isFirst);
            _selectTab(1);
            _boardNavigationIntent.value = BoardNavigationIntent(
              taskId: objectId,
            );
          case WorkspaceObjectType.schedule:
            nav.popUntil((r) => r.isFirst);
            _selectTab(1);
            _boardNavigationIntent.value = BoardNavigationIntent(
              openScheduleMode: true,
              scheduleId: objectId,
            );
          case WorkspaceObjectType.approval:
            _openApprovalObjectLink(objectId);
          case null:
            return;
        }
    }
  }

  void _handleNotificationPayload(String rawPayload) {
    if (!mounted) return;
    final payload = rawPayload.trim();
    if (payload.isEmpty) return;

    if (payload == '/board') {
      Navigator.of(context).popUntil((route) => route.isFirst);
      _selectTab(1);
      return;
    }

    final workspaceRoute = WorkspaceRoute.parse(payload);
    if (workspaceRoute != null) {
      _openWorkspaceRoute(workspaceRoute);
      return;
    }
    // Strict workspace fragments are authoritative: malformed fragments are
    // rejected instead of falling through and becoming accidental room ids.
    if (payload.startsWith('#')) return;

    _openRoomLink(payload);
  }

  Future<bool> _launchExternal(Uri uri) {
    final custom = widget.launcher;
    if (custom != null) return custom(uri);
    return launchUrl(uri, mode: LaunchMode.externalApplication);
  }

  String? _upgradeSameHostHttpsUrl(String currentUrl, String finalOrigin) {
    if (finalOrigin.isEmpty) return null;
    final cur = Uri.tryParse(currentUrl);
    final fin = Uri.tryParse(finalOrigin);
    if (cur == null || fin == null) return null;
    if (cur.scheme == 'http' &&
        fin.scheme == 'https' &&
        cur.host.toLowerCase() == fin.host.toLowerCase()) {
      return cur
          .replace(scheme: 'https', port: fin.hasPort ? fin.port : null)
          .toString();
    }
    return null;
  }

  Future<void> _handleServiceAuthAction(
    HubProfile hub,
    AuthGateType gate,
  ) async {
    final canWebLogin =
        (gate == AuthGateType.cloudflareAccess ||
            gate == AuthGateType.customProxy) &&
        widget.controller.supportsInteractiveWebLogin;
    if (canWebLogin) {
      final session = await widget.controller.runInteractiveWebLoginSession(
        hub.url,
      );
      if (!mounted) return;
      if (session != null && session.cookie.isNotEmpty) {
        final cleanedHeaders = Map<String, String>.from(hub.extraHeaders)
          ..removeWhere((k, _) {
            final lower = k.toLowerCase();
            return lower == 'cookie' ||
                lower == 'cf-access-client-id' ||
                lower == 'cf-access-client-secret' ||
                lower == 'user-agent';
          });
        cleanedHeaders['Cookie'] = session.cookie;
        if (session.userAgent.isNotEmpty) {
          cleanedHeaders['User-Agent'] = session.userAgent;
        }
        final upgradedUrl = _upgradeSameHostHttpsUrl(
          hub.url,
          session.finalOrigin,
        );
        final effectiveUrl = upgradedUrl ?? hub.url;
        ConnectionTestResult? lastTestResult;
        final reconnected = await showPostAuthConnectDialog(
          context: context,
          controller: widget.controller,
          hubUrl: effectiveUrl,
          isReconnect: true,
          runConnectionTest: () => widget.controller.testHubConnection(
            effectiveUrl,
            hub.token,
            cfAccessClientId: '',
            cfAccessClientSecret: '',
            extraHeaders: cleanedHeaders,
          ),
          onTestComplete: (res) => lastTestResult = res,
          onConfirmConnect: () async {
            // Clear any stale Service Token headers so Cloudflare Strict Service
            // Token Auth never overrides/ignores the fresh CF_Authorization cookie.
            await widget.controller.updateHubAuth(
              hub.id,
              url: upgradedUrl,
              cfAccessClientId: '',
              cfAccessClientSecret: '',
              extraHeaders: cleanedHeaders,
            );
          },
        );
        if (!mounted) return;
        if (reconnected != true &&
            lastTestResult != null &&
            !lastTestResult!.ok) {
          _selectTab(2, manageSegment: 1);
        }
        return;
      }
    }
    if (!mounted) return;
    await _openServiceAuthDialog(hub, gate);
  }

  Future<void> _openServiceAuthDialog(HubProfile hub, AuthGateType gate) async {
    final cfIdCtrl = TextEditingController(text: hub.cfAccessClientId);
    final cfSecretCtrl = TextEditingController(text: hub.cfAccessClientSecret);
    final userCtrl = TextEditingController();
    final passCtrl = TextEditingController();
    final firstExtra = hub.extraHeaders.entries.isNotEmpty
        ? hub.extraHeaders.entries.first
        : null;
    final hdrNameCtrl = TextEditingController(text: firstExtra?.key ?? '');
    final hdrValCtrl = TextEditingController(text: firstExtra?.value ?? '');

    final s = AppStrings.of(context, widget.controller);
    final title = switch (gate) {
      AuthGateType.cloudflareAccess => s.t(
        '🔐 Cloudflare Access 인증',
        '🔐 Cloudflare Access Auth',
      ),
      AuthGateType.basicAuth => s.t(
        '🔐 HTTP Basic 프록시 인증',
        '🔐 HTTP Basic Proxy Auth',
      ),
      AuthGateType.customProxy => s.t(
        '🔐 외부 프록시 인증 헤더',
        '🔐 Custom Proxy Auth Header',
      ),
      AuthGateType.none => s.t('🔐 서비스 인증', '🔐 Service Auth'),
    };
    final desc = switch (gate) {
      AuthGateType.cloudflareAccess => s.t(
        'Cloudflare Zero Trust → Access → Service Auth → Service Tokens에서 발급한 값을 입력하면 즉시 재연결합니다.',
        'Enter the Service Token issued in Cloudflare Zero Trust → Access → Service Auth to reconnect immediately.',
      ),
      AuthGateType.basicAuth => s.t(
        '프록시 서버의 아이디와 비밀번호를 입력하면 즉시 재연결합니다.',
        'Enter your proxy username and password to reconnect immediately.',
      ),
      AuthGateType.customProxy => s.t(
        '서버 앞단 인증을 통과할 HTTP 헤더 이름과 값을 입력해 주세요.',
        'Enter the HTTP header name and value required by your proxy.',
      ),
      AuthGateType.none => '',
    };

    final saved = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(title, style: const TextStyle(fontSize: 16)),
        content: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(desc, style: const TextStyle(fontSize: 12.5)),
              const SizedBox(height: 12),
              if (gate == AuthGateType.cloudflareAccess) ...[
                TextField(
                  controller: cfIdCtrl,
                  autocorrect: false,
                  decoration: const InputDecoration(
                    labelText: 'CF-Access-Client-Id',
                    hintText: 'xxxxxxxx.access',
                  ),
                ),
                const SizedBox(height: 10),
                TextField(
                  controller: cfSecretCtrl,
                  obscureText: true,
                  autocorrect: false,
                  decoration: const InputDecoration(
                    labelText: 'CF-Access-Client-Secret',
                  ),
                ),
              ] else if (gate == AuthGateType.basicAuth) ...[
                TextField(
                  controller: userCtrl,
                  autocorrect: false,
                  decoration: InputDecoration(
                    labelText: s.t('프록시 아이디', 'Proxy Username'),
                  ),
                ),
                const SizedBox(height: 10),
                TextField(
                  controller: passCtrl,
                  obscureText: true,
                  autocorrect: false,
                  decoration: InputDecoration(
                    labelText: s.t('프록시 비밀번호', 'Proxy Password'),
                  ),
                ),
              ] else ...[
                TextField(
                  controller: hdrNameCtrl,
                  autocorrect: false,
                  decoration: InputDecoration(
                    labelText: s.t('인증 헤더 이름', 'Auth Header Name'),
                    hintText: s.t('예: X-Auth-Token', 'e.g. X-Auth-Token'),
                  ),
                ),
                const SizedBox(height: 10),
                TextField(
                  controller: hdrValCtrl,
                  obscureText: true,
                  autocorrect: false,
                  decoration: InputDecoration(
                    labelText: s.t('인증 헤더 값', 'Auth Header Value'),
                  ),
                ),
              ],
            ],
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: Text(s.t('취소', 'Cancel')),
          ),
          FilledButton(
            onPressed: () => Navigator.of(ctx).pop(true),
            child: Text(s.t('저장 후 재연결', 'Save & Reconnect')),
          ),
        ],
      ),
    );

    if (saved == true && mounted) {
      if (gate == AuthGateType.cloudflareAccess) {
        await widget.controller.updateHubAuth(
          hub.id,
          cfAccessClientId: cfIdCtrl.text,
          cfAccessClientSecret: cfSecretCtrl.text,
        );
      } else if (gate == AuthGateType.basicAuth &&
          userCtrl.text.trim().isNotEmpty) {
        final creds = base64Encode(
          utf8.encode('${userCtrl.text.trim()}:${passCtrl.text}'),
        );
        final key = hub.token.trim().isEmpty
            ? 'Authorization'
            : 'Proxy-Authorization';
        await widget.controller.updateHubAuth(
          hub.id,
          extraHeaders: {...hub.extraHeaders, key: 'Basic $creds'},
        );
      } else if (hdrNameCtrl.text.trim().isNotEmpty &&
          hdrValCtrl.text.trim().isNotEmpty) {
        await widget.controller.updateHubAuth(
          hub.id,
          extraHeaders: {
            ...hub.extraHeaders,
            hdrNameCtrl.text.trim(): hdrValCtrl.text.trim(),
          },
        );
      }
    }
    cfIdCtrl.dispose();
    cfSecretCtrl.dispose();
    userCtrl.dispose();
    passCtrl.dispose();
    hdrNameCtrl.dispose();
    hdrValCtrl.dispose();
  }

  /// Centralized cross-feature deep-link handler (#102): every modal sheet pops
  /// first and returns a [_HomeSheetAction] so HomeShell always executes
  /// navigation, tab switching, hub switching, and [setPendingJumpMessage]
  /// cleanly after the modal route is dismissed.
  Future<void> _executeSheetAction(_HomeSheetAction action) async {
    if (!mounted) return;
    switch (action) {
      case _OpenRoomSheetAction(:final roomId, :final jumpMessageId):
        _pendingApprovalObjectId = null;
        if (jumpMessageId != null && jumpMessageId > 0) {
          widget.controller.setPendingJumpMessage(roomId, jumpMessageId);
        }
        await Navigator.of(context).push(
          MaterialPageRoute<void>(
            builder: (_) =>
                ChatRoomScreen(controller: widget.controller, roomId: roomId),
          ),
        );
      case _OpenTabSheetAction(:final tabIndex, :final manageSegment):
        _pendingApprovalObjectId = null;
        _selectTab(tabIndex, manageSegment: manageSegment);
      case _OpenBoardIntentSheetAction(:final taskId, :final openScheduleMode):
        _pendingApprovalObjectId = null;
        _selectTab(1);
        _boardNavigationIntent.value = BoardNavigationIntent(
          taskId: taskId,
          openScheduleMode: openScheduleMode,
        );
      case _OpenInboxRoomSheetAction(:final roomId, :final jumpMessageId):
        _pendingApprovalObjectId = null;
        _selectTab(0);
        if (jumpMessageId != null && jumpMessageId > 0) {
          widget.controller.setPendingJumpMessage(roomId, jumpMessageId);
        }
        await Navigator.of(context).push(
          MaterialPageRoute<void>(
            builder: (_) =>
                ChatRoomScreen(controller: widget.controller, roomId: roomId),
          ),
        );
      case _SwitchHubSheetAction(:final hubId):
        await widget.controller.selectHub(hubId);
      case _ToggleThemeSheetAction():
        final nextMode = widget.controller.themeMode == ThemeMode.dark
            ? ThemeMode.light
            : ThemeMode.dark;
        await widget.controller.setThemeMode(nextMode);
      case _OpenQuickTaskSheetAction():
        await _openQuickCreateTaskDialog();
      case _OpenNestedSheetAction(:final target):
        switch (target) {
          case 'ceo_inbox':
            await _openCeoInboxSheet();
          case 'search':
            await _openGlobalSearchSheet();
          case 'activity':
            await _openActivityCenterSheet();
          case 'brief':
            await _openTodayBriefSheet();
          case 'command':
            await _openCommandPaletteSheet();
          case 'hub_switcher':
            await _openHubSwitcherSheet();
        }
    }
  }

  Future<void> _openGlobalSearchSheet() async {
    final action = await showAppModalBottomSheet<_HomeSheetAction>(
      context: context,
      builder: (_) => _GlobalSearchSheet(controller: widget.controller),
    );
    if (!mounted || action == null) return;
    await _executeSheetAction(action);
  }

  Future<void> _openActivityCenterSheet() async {
    final action = await showAppModalBottomSheet<_HomeSheetAction>(
      context: context,
      builder: (_) => _ActivityCenterSheet(controller: widget.controller),
    );
    if (!mounted || action == null) return;
    await _executeSheetAction(action);
  }

  Future<void> _openCeoInboxSheet() async {
    unawaited(widget.controller.refreshInbox(silent: true));
    final action = await showAppModalBottomSheet<_HomeSheetAction>(
      context: context,
      builder: (_) => _CeoInboxSheet(controller: widget.controller),
    );
    if (!mounted || action == null) return;
    await _executeSheetAction(action);
  }

  Future<void> _openHubSwitcherSheet() async {
    final action = await showAppModalBottomSheet<_HomeSheetAction>(
      context: context,
      builder: (_) => _HubSwitcherSheet(controller: widget.controller),
    );
    if (!mounted || action == null) return;
    await _executeSheetAction(action);
  }

  Future<void> _openTodayBriefSheet() async {
    final action = await showAppModalBottomSheet<_HomeSheetAction>(
      context: context,
      builder: (_) => _TodayBriefSheet(controller: widget.controller),
    );
    if (!mounted || action == null) return;
    await _executeSheetAction(action);
  }

  Future<void> _openCommandPaletteSheet() async {
    final action = await showAppModalBottomSheet<_HomeSheetAction>(
      context: context,
      builder: (_) => _CommandPaletteSheet(controller: widget.controller),
    );
    if (!mounted || action == null) return;
    await _executeSheetAction(action);
  }

  Future<void> _openHomeMoreSheet() async {
    final action = await showAppModalBottomSheet<_HomeSheetAction>(
      context: context,
      builder: (_) => _HomeMoreSheet(controller: widget.controller),
    );
    if (!mounted || action == null) return;
    await _executeSheetAction(action);
  }

  Future<void> _openQuickCreateTaskDialog() async {
    final created = await showDialog<bool>(
      context: context,
      builder: (_) => _QuickCreateTaskDialog(controller: widget.controller),
    );
    if (created == true && mounted) {
      _selectTab(1);
      final s = AppStrings.of(context, widget.controller);
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(content: Text(s.t('새 업무를 등록했습니다.', 'Created new task.'))),
        );
    }
  }

  @override
  Widget build(BuildContext context) {
    final c = widget.controller;
    final s = AppStrings.of(context, c);
    final hub = c.activeHub;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final amberFg = AppColors.amberTextFor(Theme.of(context).brightness);
    final stateColor = switch (c.connectionState) {
      HubConnectionState.live =>
        isDark ? AppColors.emerald : AppColors.emeraldLightText,
      HubConnectionState.connecting ||
      HubConnectionState.reconnecting => amberFg,
      HubConnectionState.error =>
        isDark ? AppColors.rose : AppColors.roseLightText,
      HubConnectionState.disconnected =>
        isDark ? AppColors.darkMuted : AppColors.slateLightText,
    };
    final stateLabel = switch (c.connectionState) {
      HubConnectionState.live => 'LIVE',
      HubConnectionState.connecting => s.t('연결 중', 'Connecting'),
      HubConnectionState.reconnecting => s.t(
        '재연결 (${c.reconnectAttempt}/${c.maxReconnectAttempts})',
        'Retry (${c.reconnectAttempt}/${c.maxReconnectAttempts})',
      ),
      HubConnectionState.error => s.t('연결 실패', 'Failed'),
      HubConnectionState.disconnected => s.t('연결 끊김', 'Offline'),
    };
    final showConnectionStrip =
        c.connectionState == HubConnectionState.connecting ||
        c.connectionState == HubConnectionState.reconnecting ||
        c.connectionState == HubConnectionState.disconnected;
    final reconnectProgress =
        c.connectionState == HubConnectionState.reconnecting &&
            c.maxReconnectAttempts > 0
        ? (c.reconnectAttempt / c.maxReconnectAttempts).clamp(0.0, 1.0)
        : null;

    final isPlayStore = widget.isPlayStoreBuild ?? c.isPlayStoreBuild;
    final showDirectUpdateBanner =
        !isPlayStore && c.hasUpdateAlert && c.versionInfo != null;
    final showPlayUpdateBanner =
        isPlayStore && c.hasPlayStoreUpdate && !c.updateBannerDismissed;
    final showAnyUpdateBanner = showDirectUpdateBanner || showPlayUpdateBanner;

    final bodyContent = Column(
      children: [
        if (c.isDemoMode)
          Container(
            key: const Key('home-demo-banner'),
            width: double.infinity,
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 7),
            color: AppColors.teal.withValues(alpha: isDark ? 0.16 : 0.12),
            child: Row(
              children: [
                Icon(
                  Icons.science_outlined,
                  size: 16,
                  color: isDark ? AppColors.teal : AppColors.lightTeal,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    s.t(
                      '데모 모드 · 샘플 데이터로 체험 중',
                      'Demo Mode · Exploring sample data',
                    ),
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
                TextButton(
                  key: const Key('home-demo-exit-btn'),
                  style: TextButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                    padding: const EdgeInsets.symmetric(horizontal: 10),
                  ),
                  onPressed: () => c.exitDemoMode(),
                  child: Text(s.t('허브 연결', 'Connect Hub')),
                ),
              ],
            ),
          ),
        if (showConnectionStrip)
          _ConnectionProgressStrip(
            s: s,
            connectionState: c.connectionState,
            attempt: c.reconnectAttempt,
            maxAttempts: c.maxReconnectAttempts,
            progress: reconnectProgress,
            onRetryNow: c.reconnect,
          ),
        if (showPlayUpdateBanner)
          _PlayStoreUpdateBanner(
            s: s,
            downloaded: c.playStoreUpdateDownloaded,
            onUpdateNow: () async {
              final res = await c.startPlayStoreUpdate();
              if (!context.mounted) return;
              if (res.fallbackToStore) {
                await _launchExternal(Uri.parse(kPlayStoreUrl));
              }
            },
            onDismiss: c.dismissUpdateBanner,
          ),
        if (showDirectUpdateBanner)
          _UpdateBanner(
            s: s,
            info: c.versionInfo!,
            appVersion: c.appVersion,
            updating: c.appUpdating,
            updateProgress: c.appUpdateProgress,
            updateStatus: c.appUpdateStatus,
            onInstallNow:
                (c.versionInfo?.appUpdateAvailable ?? false) &&
                    (c.versionInfo?.latestRelease?.downloadUrl?.isNotEmpty ??
                        false)
                ? () async {
                    if (c.supportsInAppApkUpdate &&
                        (c.versionInfo?.latestRelease?.apkUrl?.isNotEmpty ??
                            false)) {
                      final res = await c.downloadAndInstallAppUpdate();
                      if (!context.mounted) return;
                      if (!res.fallbackToBrowser) {
                        if (res.message.isNotEmpty) {
                          ScaffoldMessenger.of(
                            context,
                          ).showSnackBar(SnackBar(content: Text(res.message)));
                        }
                        return;
                      }
                    }
                    final url = c.versionInfo?.latestRelease?.downloadUrl ?? '';
                    if (url.isNotEmpty) {
                      await _launchExternal(Uri.parse(url));
                    }
                  }
                : null,
            onOpenHubTab: () => _selectTab(2, manageSegment: 1),
            onDismiss: c.dismissUpdateBanner,
          ),
        if (!showAnyUpdateBanner &&
            !c.isDemoMode &&
            c.connectionState == HubConnectionState.live &&
            c.shouldShowGithubStarPrompt)
          _GithubStarBanner(
            s: s,
            onStar: () async {
              await _launchExternal(Uri.parse(HubController.kGithubRepoUrl));
              await c.markGithubStarred();
              if (!context.mounted) return;
              ScaffoldMessenger.of(context).showSnackBar(
                SnackBar(
                  content: Text(
                    s.t(
                      'GitHub Star 응원 감사합니다! ⭐',
                      'Thanks for starring on GitHub! ⭐',
                    ),
                  ),
                ),
              );
            },
            onAlreadyStarred: () => c.markGithubStarred(),
            onDismiss: () => c.dismissGithubStarPrompt(),
          ),
        if ((c.lastError != null &&
                c.connectionState == HubConnectionState.error) ||
            (c.needsReauth && !c.isDemoMode))
          _ConnectionErrorBanner(
            s: s,
            message:
                c.lastError ??
                s.t(
                  '허브 인증이 만료되었습니다. 다시 로그인해 주세요.',
                  'Hub authentication expired. Please sign in again.',
                ),
            authGate: c.lastAuthGate,
            onConfigureAuth: c.activeHub != null && !c.isDemoMode
                ? () {
                    if (c.lastAuthGate != AuthGateType.none) {
                      _handleServiceAuthAction(c.activeHub!, c.lastAuthGate);
                    } else {
                      showHubAuthSheet(context, c, c.activeHub!);
                    }
                  }
                : null,
            onRetry: c.connectActiveHub,
            onOpenHubSettings: () => _selectTab(2, manageSegment: 1),
          ),
        if (c.notificationsEnabled &&
            c.permissionStatus != null &&
            !c.permissionStatus!.notificationsGranted)
          Container(
            key: const ValueKey('notif-permission-banner'),
            width: double.infinity,
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 7),
            color: AppColors.amber.withValues(alpha: isDark ? 0.14 : 0.12),
            child: Row(
              children: [
                Icon(
                  Icons.notifications_off_outlined,
                  size: 16,
                  color: amberFg,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    s.t(
                      '기기 알림 권한이 꺼져 있어 푸시가 오지 않습니다.',
                      'Notifications are blocked — allow permission for push alerts.',
                    ),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w600,
                      color: isDark
                          ? const Color(0xFFFDE68A)
                          : const Color(0xFF92400E),
                    ),
                  ),
                ),
                TextButton(
                  style: TextButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                    padding: const EdgeInsets.symmetric(horizontal: 8),
                    minimumSize: const Size(0, 28),
                  ),
                  onPressed: () async {
                    final ok = await c.setNotificationsEnabled(true);
                    if (!ok) {
                      await c.openNotificationSettings();
                    } else {
                      await c.refreshPermissionStatus();
                    }
                  },
                  child: Text(
                    s.t('허용', 'Allow'),
                    style: const TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
              ],
            ),
          ),
        if (c.connectionState == HubConnectionState.live && c.mePeer == null)
          MaterialBanner(
            content: Text(
              s.t(
                '사람 운영자 피어가 아직 없습니다. 등록하면 1:1 및 그룹방 답장이 더 깔끔하게 연결됩니다.',
                'No human operator peer yet. Register yourself for cleaner 1:1 and group replies.',
              ),
              style: const TextStyle(fontSize: 12.5),
            ),
            leading: const Icon(Icons.person_add_alt, color: AppColors.teal),
            actions: [
              TextButton(
                onPressed: () => c.ensureHumanOperatorExists(),
                child: Text(s.t('★ 나 등록', '★ Register Me')),
              ),
            ],
          ),
        if (c.connectionState == HubConnectionState.live &&
            c.botPeers.isEmpty &&
            !c.isDemoMode)
          Container(
            key: const ValueKey('home-empty-bot-prompt'),
            width: double.infinity,
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
            color: (isDark ? AppColors.teal : AppColors.chatUnreadLight)
                .withValues(alpha: isDark ? 0.14 : 0.08),
            child: Wrap(
              spacing: 8,
              runSpacing: 6,
              alignment: WrapAlignment.spaceBetween,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(
                      Icons.rocket_launch_outlined,
                      size: 16,
                      color: isDark
                          ? AppColors.teal
                          : AppColors.chatUnreadLight,
                    ),
                    const SizedBox(width: 8),
                    Flexible(
                      child: Text(
                        s.t(
                          '아직 연결된 AI 봇이 없습니다. 시작 가이드로 첫 봇을 추가해 보세요.',
                          'No AI bots connected yet. Open Get Started to add your first bot.',
                        ),
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ),
                  ],
                ),
                Semantics(
                  button: true,
                  label: s.t('시작 가이드 열기', 'Open Get Started'),
                  child: Tooltip(
                    message: s.t('시작 가이드', 'Get Started'),
                    child: FilledButton.tonalIcon(
                      key: const ValueKey('home-empty-bot-get-started-btn'),
                      style: FilledButton.styleFrom(
                        minimumSize: const Size(48, 48),
                        visualDensity: VisualDensity.standard,
                        tapTargetSize: MaterialTapTargetSize.padded,
                      ),
                      onPressed: () => showGetStartedOnboardingSheet(
                        context,
                        c,
                        onOpenTab: (i) => _selectTab(i),
                      ),
                      icon: const Icon(Icons.rocket_launch_rounded, size: 16),
                      label: Text(s.t('시작 가이드', 'Get Started')),
                    ),
                  ),
                ),
              ],
            ),
          ),
        Expanded(
          child: IndexedStack(
            index: _tabIndex,
            children: [
              ChatsTab(controller: c),
              BoardTab(controller: c, navigationIntent: _boardNavigationIntent),
              ManageTab(
                controller: c,
                segmentIndex: _manageSegment,
                onSegmentChanged: (seg) {
                  final next = seg.clamp(0, 1);
                  if (_manageSegment != next) {
                    setState(() => _manageSegment = next);
                  }
                },
                launcher: widget.launcher,
                isPlayStoreBuild: isPlayStore,
                onOpenTab: (i) => _selectTab(i),
              ),
            ],
          ),
        ),
      ],
    );

    final chatsBadgeIcon = Badge(
      isLabelVisible: c.totalUnreadCount > 0,
      backgroundColor: isDark
          ? AppColors.unreadBadgeDarkBg
          : AppColors.roseLightText,
      textColor: AppColors.unreadBadgeDarkFg,
      label: Text('${c.totalUnreadCount}'),
      child: const KubaiDuoIcon(KubaiIconName.chat, size: 22),
    );
    final chatsSelectedBadgeIcon = Badge(
      isLabelVisible: c.totalUnreadCount > 0,
      backgroundColor: isDark
          ? AppColors.unreadBadgeDarkBg
          : AppColors.roseLightText,
      textColor: AppColors.unreadBadgeDarkFg,
      label: Text('${c.totalUnreadCount}'),
      child: const KubaiDuoIcon(KubaiIconName.chat, size: 22, active: true),
    );
    final boardBadgeIcon = Badge(
      isLabelVisible: c.reviewTaskCount > 0,
      backgroundColor: isDark
          ? AppColors.unreadBadgeDarkBg
          : AppColors.roseLightText,
      textColor: AppColors.unreadBadgeDarkFg,
      label: Text('${c.reviewTaskCount}'),
      child: const KubaiDuoIcon(
        KubaiIconName.board,
        size: 22,
        compatIcon: Icons.view_kanban_outlined,
      ),
    );
    final boardSelectedBadgeIcon = Badge(
      isLabelVisible: c.reviewTaskCount > 0,
      backgroundColor: isDark
          ? AppColors.unreadBadgeDarkBg
          : AppColors.roseLightText,
      textColor: AppColors.unreadBadgeDarkFg,
      label: Text('${c.reviewTaskCount}'),
      child: const KubaiDuoIcon(KubaiIconName.board, size: 22, active: true),
    );
    final manageBadgeIcon = Badge(
      isLabelVisible: c.pendingApprovals.isNotEmpty,
      backgroundColor: isDark
          ? AppColors.unreadBadgeDarkBg
          : AppColors.roseLightText,
      textColor: AppColors.unreadBadgeDarkFg,
      label: Text('${c.pendingApprovals.length}'),
      child: const KubaiDuoIcon(
        KubaiIconName.tune,
        size: 22,
        compatIcon: Icons.smart_toy_outlined,
      ),
    );
    final manageSelectedBadgeIcon = Badge(
      isLabelVisible: c.pendingApprovals.isNotEmpty,
      backgroundColor: isDark
          ? AppColors.unreadBadgeDarkBg
          : AppColors.roseLightText,
      textColor: AppColors.unreadBadgeDarkFg,
      label: Text('${c.pendingApprovals.length}'),
      child: const KubaiDuoIcon(
        KubaiIconName.tune,
        size: 22,
        active: true,
      ),
    );
    final showInboxInAppBar = c.inboxActionCount > 0 || c.isAdvancedMode;

    final isLive = c.connectionState == HubConnectionState.live;
    final showReconnectBtn =
        c.connectionState == HubConnectionState.error ||
        c.connectionState == HubConnectionState.disconnected ||
        c.connectionState == HubConnectionState.reconnecting;
    final activityCount =
        c.pendingApprovals.length + c.totalUnreadCount + c.reviewTaskCount;

    return LayoutBuilder(
      builder: (context, constraints) {
        final isWide = constraints.maxWidth >= kTabletRailBreakpoint;
        final titleBase = Theme.of(context).textTheme.titleMedium;
        return Scaffold(
          appBar: AppBar(
            backgroundColor: isDark
                ? AppColors.darkChrome
                : AppColors.lightCard,
            titleSpacing: 8,
            bottom: PreferredSize(
              preferredSize: const Size.fromHeight(0.6),
              child: Container(
                height: 0.6,
                color: isDark
                    ? Colors.white.withValues(alpha: 0.08)
                    : const Color(0xFFE5ECF2),
              ),
            ),
            title: Semantics(
              button: true,
              label: s.t(
                '허브 전환: ${hub?.name ?? 'OpenHubBot'}',
                'Switch hub: ${hub?.name ?? 'OpenHubBot'}',
              ),
              child: Tooltip(
                message: s.t('허브 빠른 전환', 'Quick switch hub'),
                child: InkWell(
                  key: const ValueKey('home-hub-switcher-btn'),
                  borderRadius: BorderRadius.circular(10),
                  onTap: _openHubSwitcherSheet,
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(
                      minWidth: 48,
                      minHeight: 48,
                    ),
                    child: Padding(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 6,
                        vertical: 2,
                      ),
                      child: Column(
                        mainAxisAlignment: MainAxisAlignment.center,
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Container(
                                key: const ValueKey('home-hub-live-dot'),
                                width: 8,
                                height: 8,
                                decoration: BoxDecoration(
                                  color: stateColor,
                                  shape: BoxShape.circle,
                                  boxShadow: isLive
                                      ? [
                                          BoxShadow(
                                            color: stateColor.withValues(
                                              alpha: 0.4,
                                            ),
                                            blurRadius: 4,
                                          ),
                                        ]
                                      : null,
                                ),
                              ),
                              const SizedBox(width: 7),
                              Flexible(
                                child: Text(
                                  hub?.name ?? 'OpenHubBot',
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: (titleBase ?? const TextStyle())
                                      .copyWith(
                                        fontWeight: FontWeight.w700,
                                        letterSpacing: -0.3,
                                        height: 1.15,
                                      ),
                                ),
                              ),
                              const SizedBox(width: 2),
                              Icon(
                                Icons.keyboard_arrow_down_rounded,
                                size: 18,
                                color: isDark
                                    ? AppColors.darkSoft
                                    : AppColors.slateLightText,
                              ),
                            ],
                          ),
                          if (!isLive) ...[
                            const SizedBox(height: 2),
                            Container(
                              key: const ValueKey('home-hub-status-subtitle'),
                              padding: const EdgeInsets.symmetric(
                                horizontal: 6,
                                vertical: 1,
                              ),
                              decoration: BoxDecoration(
                                color: stateColor.withValues(alpha: 0.14),
                                borderRadius: BorderRadius.circular(999),
                                border: Border.all(
                                  color: stateColor.withValues(alpha: 0.45),
                                ),
                              ),
                              child: Text(
                                stateLabel,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(
                                  fontSize: 9.5,
                                  fontWeight: FontWeight.w700,
                                  letterSpacing: 0.15,
                                  height: 1.1,
                                  fontFeatures: const [
                                    FontFeature.tabularFigures(),
                                  ],
                                  color: stateColor,
                                ),
                              ),
                            ),
                          ],
                        ],
                      ),
                    ),
                  ),
                ),
              ),
            ),
            actions: [
              if (showInboxInAppBar)
                Semantics(
                  button: true,
                  label: s.t('CEO 결정 인박스', 'CEO decision inbox'),
                  child: IconButton(
                    key: const Key('home-ceo-inbox-btn'),
                    style: IconButton.styleFrom(
                      minimumSize: const Size(48, 48),
                      visualDensity: VisualDensity.standard,
                      tapTargetSize: MaterialTapTargetSize.padded,
                    ),
                    tooltip: s.t('CEO 인박스', 'CEO Inbox'),
                    icon: Badge(
                      isLabelVisible: c.inboxActionCount > 0,
                      backgroundColor: isDark
                          ? AppColors.unreadBadgeDarkBg
                          : AppColors.roseLightText,
                      textColor: AppColors.unreadBadgeDarkFg,
                      label: Text('${c.inboxActionCount}'),
                      child: const Icon(Icons.inbox_rounded, size: 21),
                    ),
                    onPressed: _openCeoInboxSheet,
                  ),
                ),
              Semantics(
                button: true,
                label: s.t('전체 검색', 'Global search'),
                child: IconButton(
                  key: const Key('home-global-search-btn'),
                  style: IconButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    visualDensity: VisualDensity.standard,
                    tapTargetSize: MaterialTapTargetSize.padded,
                  ),
                  tooltip: s.t('전체 검색', 'Global search'),
                  icon: const KubaiDuoIcon(KubaiIconName.search, size: 21),
                  onPressed: _openGlobalSearchSheet,
                ),
              ),
              Semantics(
                button: true,
                label: activityCount > 0
                    ? s.t(
                        '더보기 메뉴 (알림 $activityCount건)',
                        'More menu ($activityCount pending)',
                      )
                    : s.t('더보기 메뉴', 'More menu'),
                child: IconButton(
                  key: const ValueKey('home-more-menu-btn'),
                  style: IconButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    visualDensity: VisualDensity.standard,
                    tapTargetSize: MaterialTapTargetSize.padded,
                  ),
                  tooltip: s.t('더보기', 'More'),
                  icon: Badge(
                    isLabelVisible: activityCount > 0,
                    smallSize: 8,
                    backgroundColor: isDark
                        ? AppColors.unreadBadgeDarkBg
                        : AppColors.roseLightText,
                    child: const Icon(Icons.more_horiz_rounded, size: 22),
                  ),
                  onPressed: _openHomeMoreSheet,
                ),
              ),
              if (showReconnectBtn)
                IconButton(
                  key: const Key('home-reconnect-btn'),
                  style: IconButton.styleFrom(
                    minimumSize: constraints.maxWidth < 420
                        ? const Size(40, 48)
                        : const Size(48, 48),
                    padding: constraints.maxWidth < 420
                        ? EdgeInsets.zero
                        : null,
                    visualDensity: constraints.maxWidth < 420
                        ? VisualDensity.compact
                        : VisualDensity.standard,
                    tapTargetSize: constraints.maxWidth < 420
                        ? MaterialTapTargetSize.shrinkWrap
                        : MaterialTapTargetSize.padded,
                  ),
                  tooltip: s.t('다시 연결', 'Reconnect'),
                  icon: KubaiDuoIcon(
                    KubaiIconName.refresh,
                    size: constraints.maxWidth < 420 ? 19 : 21,
                  ),
                  onPressed: c.connectActiveHub,
                ),
            ],
          ),
          body: isWide
              ? Row(
                  children: [
                    NavigationRail(
                      key: const ValueKey('home-navigation-rail'),
                      selectedIndex: _tabIndex,
                      labelType: NavigationRailLabelType.all,
                      backgroundColor: isDark
                          ? AppColors.darkChrome
                          : AppColors.lightCard,
                      indicatorColor:
                          (isDark ? AppColors.teal : AppColors.lightTeal)
                              .withValues(alpha: 0.16),
                      onDestinationSelected: _selectTab,
                      destinations: [
                        NavigationRailDestination(
                          icon: chatsBadgeIcon,
                          selectedIcon: chatsSelectedBadgeIcon,
                          label: Text(s.t('대화방', 'Chats')),
                        ),
                        NavigationRailDestination(
                          icon: boardBadgeIcon,
                          selectedIcon: boardSelectedBadgeIcon,
                          label: Text(s.t('현황판', 'Board')),
                        ),
                        NavigationRailDestination(
                          icon: manageBadgeIcon,
                          selectedIcon: manageSelectedBadgeIcon,
                          label: Text(s.t('봇·설정', 'Manage')),
                        ),
                      ],
                    ),
                    VerticalDivider(
                      width: 1,
                      thickness: 0.8,
                      color: isDark
                          ? Colors.white.withValues(alpha: 0.08)
                          : const Color(0xFFE5ECF2),
                    ),
                    Expanded(child: bodyContent),
                  ],
                )
              : bodyContent,
          bottomNavigationBar: isWide
              ? null
              : Container(
                  decoration: BoxDecoration(
                    // Concept 1/2 bottom bar: white/ivory surface in light,
                    // #0F172A chrome in dark, with a crisp hairline on top.
                    color: isDark ? AppColors.darkChrome : AppColors.lightCard,
                    borderRadius: const BorderRadius.vertical(
                      top: Radius.circular(AppRadius.card),
                    ),
                    border: Border(
                      top: BorderSide(
                        color: isDark
                            ? AppColors.darkBorder
                            : AppColors.lightBorder,
                        width: 1,
                      ),
                    ),
                    boxShadow: [
                      BoxShadow(
                        color: Colors.black.withValues(
                          alpha: isDark ? 0.24 : 0.06,
                        ),
                        blurRadius: 10,
                        offset: const Offset(0, -2),
                      ),
                    ],
                  ),
                  child: ClipRRect(
                    borderRadius: const BorderRadius.vertical(
                      top: Radius.circular(AppRadius.card),
                    ),
                    child: NavigationBar(
                      selectedIndex: _tabIndex,
                      onDestinationSelected: _selectTab,
                      destinations: [
                        NavigationDestination(
                          icon: chatsBadgeIcon,
                          selectedIcon: chatsSelectedBadgeIcon,
                          label: s.t('대화방', 'Chats'),
                        ),
                        NavigationDestination(
                          icon: boardBadgeIcon,
                          selectedIcon: boardSelectedBadgeIcon,
                          label: s.t('현황판', 'Board'),
                        ),
                        NavigationDestination(
                          icon: manageBadgeIcon,
                          selectedIcon: manageSelectedBadgeIcon,
                          label: s.t('봇·설정', 'Manage'),
                        ),
                      ],
                    ),
                  ),
                ),
        );
      },
    );
  }
}

class _PlayStoreUpdateBanner extends StatelessWidget {
  const _PlayStoreUpdateBanner({
    required this.s,
    required this.downloaded,
    required this.onUpdateNow,
    required this.onDismiss,
  });

  final AppStrings s;
  final bool downloaded;
  final VoidCallback onUpdateNow;
  final VoidCallback onDismiss;

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final emeraldFg = isDark ? AppColors.emerald : AppColors.emeraldLightText;
    return Container(
      key: const ValueKey('home-play-update-banner'),
      width: double.infinity,
      color: AppColors.emerald.withValues(alpha: 0.14),
      padding: const EdgeInsets.fromLTRB(14, 6, 4, 6),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Icon(Icons.shop_rounded, size: 18, color: emeraldFg),
              const SizedBox(width: 10),
              Expanded(
                child: Text(
                  downloaded
                      ? s.t(
                          'Google Play 업데이트 다운로드 완료 · 재시작하여 설치하세요',
                          'Google Play update ready · Restart to install',
                        )
                      : s.t(
                          'Google Play에 새 앱 버전이 있습니다',
                          'A new app update is available on Google Play',
                        ),
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
              IconButton(
                tooltip: s.t('닫기', 'Dismiss'),
                visualDensity: VisualDensity.compact,
                icon: const Icon(Icons.close, size: 18),
                onPressed: onDismiss,
              ),
            ],
          ),
          Wrap(
            alignment: WrapAlignment.end,
            spacing: 6,
            runSpacing: 4,
            children: [
              TextButton(
                key: const ValueKey('home-play-update-action'),
                style: TextButton.styleFrom(
                  visualDensity: VisualDensity.compact,
                ),
                onPressed: onUpdateNow,
                child: Text(
                  downloaded
                      ? s.t('재시작', 'Restart')
                      : s.t('Google Play 업데이트', 'Update'),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

/// Compact, dismissible strip shown right under the AppBar when the hub says
/// an app and/or server update is available. Its only job is to tell the user
/// *what* is out of date and get them to the 허브 tab, where the full
/// version-sync card (download / server update / copy command) lives.
class _UpdateBanner extends StatelessWidget {
  const _UpdateBanner({
    required this.s,
    required this.info,
    required this.appVersion,
    required this.onOpenHubTab,
    required this.onDismiss,
    this.updating = false,
    this.updateProgress,
    this.updateStatus,
    this.onInstallNow,
  });

  final AppStrings s;
  final VersionInfo info;
  final String appVersion;
  final VoidCallback onOpenHubTab;
  final VoidCallback onDismiss;
  final bool updating;
  final double? updateProgress;
  final String? updateStatus;
  final VoidCallback? onInstallNow;

  /// Builds the `앱 vX → vY / 서버 vZ → vW` detail. Target app version is the
  /// latest GitHub release (falls back to the hub's expected `app_version`);
  /// target server version is the hub's `app_version`, i.e. the version the
  /// repo/package is actually at.
  String get _detail {
    if (updating && updateStatus != null) return updateStatus!;
    final parts = <String>[];
    if (info.appUpdateAvailable) {
      final target = info.latestRelease?.label ?? '';
      final to = target.isNotEmpty ? target : info.appVersion;
      parts.add(
        s.t(
          '앱 v$appVersion${to.isNotEmpty ? ' → v$to' : ''}',
          'App v$appVersion${to.isNotEmpty ? ' → v$to' : ''}',
        ),
      );
    }
    if (info.serverUpdateAvailable) {
      final from = info.serverVersion.isNotEmpty ? info.serverVersion : '?';
      final target = info.latestRelease?.label ?? '';
      parts.add(
        s.t(
          '서버 v$from${target.isNotEmpty ? ' → v$target' : ''}',
          'Server v$from${target.isNotEmpty ? ' → v$target' : ''}',
        ),
      );
    }
    if (parts.isEmpty) return s.t('새 업데이트 있음', 'Update available');
    return s.t(
      '새 업데이트 있음 · ${parts.join(' / ')}',
      'Update available · ${parts.join(' / ')}',
    );
  }

  @override
  Widget build(BuildContext context) {
    final amberFg = AppColors.amberTextFor(Theme.of(context).brightness);
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        Container(
          width: double.infinity,
          color: AppColors.amber.withValues(alpha: 0.14),
          padding: const EdgeInsets.fromLTRB(14, 6, 4, 6),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Icon(Icons.system_update_alt, size: 18, color: amberFg),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Text(
                      _detail,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ),
                  IconButton(
                    tooltip: s.t('닫기', 'Dismiss'),
                    visualDensity: VisualDensity.compact,
                    icon: const Icon(Icons.close, size: 18),
                    onPressed: onDismiss,
                  ),
                ],
              ),
              Wrap(
                alignment: WrapAlignment.end,
                spacing: 6,
                runSpacing: 4,
                children: [
                  if (onInstallNow != null)
                    TextButton(
                      style: TextButton.styleFrom(
                        visualDensity: VisualDensity.compact,
                      ),
                      onPressed: updating ? null : onInstallNow,
                      child: Text(
                        updating
                            ? s.t('다운로드 중', 'Downloading')
                            : s.t('지금 업데이트', 'Update now'),
                      ),
                    ),
                  TextButton(
                    style: TextButton.styleFrom(
                      visualDensity: VisualDensity.compact,
                    ),
                    onPressed: onOpenHubTab,
                    child: Text(s.t('허브 탭', 'Hubs')),
                  ),
                ],
              ),
            ],
          ),
        ),
        if (updating)
          LinearProgressIndicator(
            minHeight: 3,
            value: updateProgress,
            color: amberFg,
          ),
      ],
    );
  }
}

class _GithubStarBanner extends StatelessWidget {
  const _GithubStarBanner({
    required this.s,
    required this.onStar,
    required this.onAlreadyStarred,
    required this.onDismiss,
  });

  final AppStrings s;
  final VoidCallback onStar;
  final VoidCallback onAlreadyStarred;
  final VoidCallback onDismiss;

  @override
  Widget build(BuildContext context) {
    final amberFg = AppColors.amberTextFor(Theme.of(context).brightness);
    return Container(
      key: const ValueKey('github-star-banner'),
      width: double.infinity,
      color: AppColors.amber.withValues(alpha: 0.11),
      padding: const EdgeInsets.fromLTRB(12, 6, 4, 6),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Icon(Icons.star_rounded, size: 18, color: amberFg),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  s.t(
                    'OpenHubBot이 도움이 되셨나요? GitHub Star로 응원해 주세요!',
                    'Finding OpenHubBot helpful? Support us with a GitHub Star!',
                  ),
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
              IconButton(
                key: const ValueKey('github-star-dismiss-btn'),
                tooltip: s.t('나중에 보기', 'Remind later'),
                iconSize: 17,
                visualDensity: VisualDensity.compact,
                onPressed: onDismiss,
                icon: const Icon(Icons.close),
              ),
            ],
          ),
          const SizedBox(height: 4),
          Padding(
            padding: const EdgeInsets.only(right: 6),
            child: Wrap(
              alignment: WrapAlignment.end,
              crossAxisAlignment: WrapCrossAlignment.center,
              spacing: 6,
              runSpacing: 4,
              children: [
                FilledButton.tonal(
                  key: const ValueKey('github-star-go-btn'),
                  style: FilledButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                    padding: const EdgeInsets.symmetric(horizontal: 10),
                  ),
                  onPressed: onStar,
                  child: const Text('⭐ Star', style: TextStyle(fontSize: 11.5)),
                ),
                TextButton(
                  key: const ValueKey('github-star-already-btn'),
                  style: TextButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                    padding: const EdgeInsets.symmetric(horizontal: 8),
                  ),
                  onPressed: onAlreadyStarred,
                  child: Text(
                    s.t('이미 했어요', 'Already did'),
                    style: const TextStyle(fontSize: 11.5),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _ConnectionProgressStrip extends StatelessWidget {
  const _ConnectionProgressStrip({
    required this.s,
    required this.connectionState,
    required this.attempt,
    required this.maxAttempts,
    required this.progress,
    required this.onRetryNow,
  });

  final AppStrings s;
  final HubConnectionState connectionState;
  final int attempt;
  final int maxAttempts;
  final double? progress;
  final VoidCallback onRetryNow;

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final isDisconnected = connectionState == HubConnectionState.disconnected;
    final amberFg = AppColors.amberTextFor(Theme.of(context).brightness);
    final fgColor = isDisconnected
        ? (isDark ? AppColors.darkSoft : AppColors.slateLightText)
        : amberFg;
    final bgColor = isDisconnected
        ? (isDark
              ? AppColors.darkMuted.withValues(alpha: 0.16)
              : AppColors.slateLightText.withValues(alpha: 0.10))
        : AppColors.amber.withValues(alpha: isDark ? 0.12 : 0.11);
    final icon = isDisconnected ? Icons.cloud_off_rounded : Icons.sync_rounded;
    final label = switch (connectionState) {
      HubConnectionState.reconnecting => s.t(
        '허브에 다시 연결 중… ($attempt/$maxAttempts)',
        'Reconnecting to hub… ($attempt/$maxAttempts)',
      ),
      HubConnectionState.disconnected => s.t(
        '허브 연결이 끊겼습니다',
        'Disconnected from hub',
      ),
      _ => s.t('허브에 연결하는 중…', 'Connecting to hub…'),
    };
    final retryLabel = isDisconnected
        ? s.t('다시 연결', 'Retry')
        : s.t('지금 재시도', 'Retry now');
    return Semantics(
      liveRegion: true,
      container: true,
      label: label,
      child: Column(
        key: const ValueKey('home-connection-banner'),
        mainAxisSize: MainAxisSize.min,
        children: [
          if (!isDisconnected)
            LinearProgressIndicator(
              minHeight: 3,
              value: progress,
              color: amberFg,
              backgroundColor: AppColors.amber.withValues(alpha: 0.18),
            ),
          Container(
            width: double.infinity,
            color: bgColor,
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 2),
            child: Row(
              children: [
                Icon(icon, size: 16, color: fgColor),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    label,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w600,
                      color: fgColor,
                    ),
                  ),
                ),
                TextButton(
                  key: const ValueKey('home-connection-retry-btn'),
                  style: TextButton.styleFrom(
                    foregroundColor: fgColor,
                    minimumSize: const Size(48, 48),
                    tapTargetSize: MaterialTapTargetSize.padded,
                    padding: const EdgeInsets.symmetric(horizontal: 10),
                  ),
                  onPressed: onRetryNow,
                  child: Text(
                    retryLabel,
                    style: const TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _ConnectionErrorBanner extends StatelessWidget {
  const _ConnectionErrorBanner({
    required this.s,
    required this.message,
    required this.onRetry,
    required this.onOpenHubSettings,
    this.authGate = AuthGateType.none,
    this.onConfigureAuth,
  });

  final AppStrings s;
  final String message;
  final VoidCallback onRetry;
  final VoidCallback onOpenHubSettings;
  final AuthGateType authGate;
  final VoidCallback? onConfigureAuth;

  String get _authButtonLabel => switch (authGate) {
    AuthGateType.cloudflareAccess => s.t(
      '🔐 Cloudflare 로그인',
      '🔐 Cloudflare Login',
    ),
    AuthGateType.basicAuth => s.t('🔐 프록시 로그인', '🔐 Proxy Login'),
    AuthGateType.customProxy => s.t('🔐 서비스 로그인', '🔐 Service Login'),
    AuthGateType.none => '',
  };

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final roseFg = isDark ? AppColors.rose : AppColors.roseLightText;
    return Container(
      width: double.infinity,
      color: AppColors.rose.withValues(alpha: 0.13),
      padding: const EdgeInsets.fromLTRB(14, 10, 10, 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Padding(
                padding: const EdgeInsets.only(top: 1),
                child: Icon(Icons.error_outline, size: 18, color: roseFg),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      s.t('허브 연결 실패', 'Hub connection failed'),
                      style: TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w700,
                        color: roseFg,
                      ),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      message,
                      maxLines: 4,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontSize: 12),
                    ),
                  ],
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          Wrap(
            alignment: WrapAlignment.end,
            spacing: 6,
            runSpacing: 4,
            children: [
              if (onConfigureAuth != null && authGate != AuthGateType.none)
                FilledButton(
                  style: FilledButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                  ),
                  onPressed: onConfigureAuth,
                  child: Text(_authButtonLabel),
                ),
              TextButton(
                style: TextButton.styleFrom(
                  visualDensity: VisualDensity.compact,
                ),
                onPressed: onOpenHubSettings,
                child: Text(s.t('허브 설정', 'Hub Settings')),
              ),
              FilledButton.tonal(
                style: FilledButton.styleFrom(
                  visualDensity: VisualDensity.compact,
                ),
                onPressed: onRetry,
                child: Text(s.t('다시 연결', 'Reconnect')),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

sealed class _HomeSheetAction {
  const _HomeSheetAction();
}

class _OpenRoomSheetAction extends _HomeSheetAction {
  const _OpenRoomSheetAction(this.roomId, {this.jumpMessageId});

  final String roomId;
  final int? jumpMessageId;
}

class _OpenTabSheetAction extends _HomeSheetAction {
  const _OpenTabSheetAction(this.tabIndex, {this.manageSegment});

  final int tabIndex;
  final int? manageSegment;
}

class _OpenBoardIntentSheetAction extends _HomeSheetAction {
  const _OpenBoardIntentSheetAction({
    this.taskId,
    this.openScheduleMode = false,
  });

  final int? taskId;
  final bool openScheduleMode;
}

class _OpenInboxRoomSheetAction extends _HomeSheetAction {
  const _OpenInboxRoomSheetAction(this.roomId, {this.jumpMessageId});

  final String roomId;
  final int? jumpMessageId;
}

class _SwitchHubSheetAction extends _HomeSheetAction {
  const _SwitchHubSheetAction(this.hubId);

  final String hubId;
}

class _ToggleThemeSheetAction extends _HomeSheetAction {
  const _ToggleThemeSheetAction();
}

class _OpenQuickTaskSheetAction extends _HomeSheetAction {
  const _OpenQuickTaskSheetAction();
}

class _OpenNestedSheetAction extends _HomeSheetAction {
  const _OpenNestedSheetAction(this.target);

  final String target;
}

class _GlobalMessageHit {
  const _GlobalMessageHit({required this.roomId, required this.message});

  final String roomId;
  final ChatMessage message;
}

class _GlobalSearchSheet extends StatefulWidget {
  const _GlobalSearchSheet({required this.controller});

  final HubController controller;

  @override
  State<_GlobalSearchSheet> createState() => _GlobalSearchSheetState();
}

class _GlobalSearchSheetState extends State<_GlobalSearchSheet> {
  final TextEditingController _queryCtrl = TextEditingController();
  String _typeFilter = 'all';

  @override
  void dispose() {
    _queryCtrl.dispose();
    super.dispose();
  }

  List<String> _matchingRooms(String query) {
    final c = widget.controller;
    final roomIds = <String>[...c.allRoomIds];
    for (final pair in c.botToBotRooms) {
      if (!roomIds.contains(pair.id)) roomIds.add(pair.id);
    }
    return roomIds.where((rid) {
      if (rid == 'history') return false;
      if (query.isEmpty) return true;
      final title = c.roomTitle(rid).toLowerCase();
      if (title.contains(query) || rid.toLowerCase().contains(query)) {
        return true;
      }
      final latest = c.latestMessageForRoom(rid);
      if (latest != null && latest.text.toLowerCase().contains(query)) {
        return true;
      }
      return false;
    }).toList();
  }

  List<_GlobalMessageHit> _matchingMessages(String query) {
    final c = widget.controller;
    final cached = c.messages;
    final seenIds = <int>{};
    final hits = <_GlobalMessageHit>[];

    void scanRoom(String roomId, List<ChatMessage> list) {
      for (final msg in list) {
        if (msg.id > 0 && !seenIds.add(msg.id)) continue;
        if (query.isEmpty) {
          hits.add(_GlobalMessageHit(roomId: roomId, message: msg));
          continue;
        }
        final sender = c.senderLabelFor(msg).toLowerCase();
        final text = msg.text.toLowerCase();
        final attachments = msg.attachments
            .map((a) => a.name.toLowerCase())
            .join(' ');
        if (text.contains(query) ||
            sender.contains(query) ||
            attachments.contains(query)) {
          hits.add(_GlobalMessageHit(roomId: roomId, message: msg));
        }
      }
    }

    for (final entry in cached.entries) {
      if (entry.key == 'history') continue;
      scanRoom(entry.key, entry.value);
    }
    final historyMsgs = cached['history'];
    if (historyMsgs != null) {
      scanRoom('history', historyMsgs);
    }

    hits.sort((a, b) {
      final ta =
          DateTime.tryParse(a.message.sentAt)?.millisecondsSinceEpoch ?? 0;
      final tb =
          DateTime.tryParse(b.message.sentAt)?.millisecondsSinceEpoch ?? 0;
      if (ta != tb) return tb.compareTo(ta);
      return b.message.id.compareTo(a.message.id);
    });
    return hits;
  }

  List<TaskItem> _matchingTasks(String query) {
    final c = widget.controller;
    return c.tasks.where((t) {
      if (query.isEmpty) return true;
      final assignees = t.assignees
          .map((id) => '${c.peerLabelById(id)} $id')
          .join(' ');
      final hay =
          '#${t.id} ${t.title} ${t.description} ${t.latestUpdate} ${t.status} ${t.priority} $assignees'
              .toLowerCase();
      return hay.contains(query);
    }).toList();
  }

  List<PeerInfo> _matchingPeers(String query) {
    final c = widget.controller;
    final hostLabels = <String, String>{
      for (final h in c.hostPeers) h.id: h.label,
    };
    return c.peers.where((p) {
      if (p.isHuman || p.isHost) return false;
      if (query.isEmpty) return true;
      final hostLabel = p.hostId != null ? (hostLabels[p.hostId!] ?? '') : '';
      final hay =
          '${p.label} ${p.id} ${p.alias ?? ''} ${p.displayName ?? ''} ${p.agentName ?? ''} ${p.summary} ${p.role ?? ''} ${p.kind ?? ''} ${p.hostAlias ?? ''} ${p.hostId ?? ''} $hostLabel ${p.status}'
              .toLowerCase();
      return hay.contains(query);
    }).toList();
  }

  Widget _buildSectionLabel(
    BuildContext context,
    String title,
    int count,
    Color accent,
  ) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 10, 16, 4),
      child: Row(
        children: [
          Flexible(
            child: Text(
              title,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w700,
                color: accent,
              ),
            ),
          ),
          const SizedBox(width: 6),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
            decoration: BoxDecoration(
              color: accent.withValues(alpha: 0.14),
              borderRadius: BorderRadius.circular(999),
            ),
            child: Text(
              '$count',
              style: TextStyle(
                fontSize: 10.5,
                fontWeight: FontWeight.w700,
                fontFeatures: const [FontFeature.tabularFigures()],
                color: accent,
              ),
            ),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final c = widget.controller;
    final s = AppStrings.of(context, c);
    final cs = Theme.of(context).colorScheme;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final accentFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final mutedColor = cs.onSurface.withValues(alpha: isDark ? 0.76 : 0.72);
    final query = _queryCtrl.text.trim().toLowerCase();

    final roomHits = _matchingRooms(query);
    final msgHits = _matchingMessages(query);
    final taskHits = _matchingTasks(query);
    final peerHits = _matchingPeers(query);
    final totalHits =
        roomHits.length + msgHits.length + taskHits.length + peerHits.length;

    final filterChips = <(String, String)>[
      ('all', s.t('전체 ($totalHits)', 'All ($totalHits)')),
      ('rooms', s.t('대화방 (${roomHits.length})', 'Rooms (${roomHits.length})')),
      (
        'messages',
        s.t('메시지 (${msgHits.length})', 'Messages (${msgHits.length})'),
      ),
      ('tasks', s.t('업무 (${taskHits.length})', 'Tasks (${taskHits.length})')),
      ('bots', s.t('봇 (${peerHits.length})', 'Bots (${peerHits.length})')),
    ];

    final showRooms = _typeFilter == 'all' || _typeFilter == 'rooms';
    final showMessages = _typeFilter == 'all' || _typeFilter == 'messages';
    final showTasks = _typeFilter == 'all' || _typeFilter == 'tasks';
    final showBots = _typeFilter == 'all' || _typeFilter == 'bots';

    final visibleRooms = showRooms ? roomHits : const <String>[];
    final visibleMessages = showMessages
        ? msgHits.take(_typeFilter == 'all' ? 20 : 50).toList()
        : const <_GlobalMessageHit>[];
    final visibleTasks = showTasks ? taskHits : const <TaskItem>[];
    final visiblePeers = showBots ? peerHits : const <PeerInfo>[];
    final hasVisibleHits =
        visibleRooms.isNotEmpty ||
        visibleMessages.isNotEmpty ||
        visibleTasks.isNotEmpty ||
        visiblePeers.isNotEmpty;

    final maxHeight = MediaQuery.sizeOf(context).height * 0.84;

    return SizedBox(
      key: const Key('global-search-sheet'),
      height: maxHeight,
      child: Column(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 10, 6, 4),
            child: KubaiSheetHeader(
              title: s.t('전체 검색', 'Global Search'),
              icon: KubaiIconName.search,
              accentColor: accentFg,
              closeButtonKey: const Key('global-search-close-btn'),
              closeTooltip: s.t('닫기', 'Close'),
              onClose: () => Navigator.of(context).pop(),
            ),
          ),
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 2, 16, 8),
            child: TextField(
              key: const Key('global-search-input'),
              controller: _queryCtrl,
              onChanged: (_) => setState(() {}),
              textInputAction: TextInputAction.search,
              decoration: InputDecoration(
                hintText: s.t(
                  '대화방, 메시지, 업무, 봇 검색…',
                  'Search rooms, messages, tasks, bots…',
                ),
                prefixIcon: const Padding(
                  padding: EdgeInsets.all(12),
                  child: KubaiDuoIcon(KubaiIconName.search, size: 18),
                ),
                isDense: true,
                contentPadding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 10,
                ),
                suffixIcon: _queryCtrl.text.isNotEmpty
                    ? IconButton(
                        key: const Key('global-search-clear-btn'),
                        style: IconButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          visualDensity: VisualDensity.standard,
                        ),
                        tooltip: s.t('검색어 지우기', 'Clear search'),
                        icon: const Icon(Icons.clear_rounded, size: 18),
                        onPressed: () {
                          _queryCtrl.clear();
                          setState(() {});
                        },
                      )
                    : null,
              ),
            ),
          ),
          ConstrainedBox(
            constraints: const BoxConstraints(minHeight: 52),
            child: SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 2),
              child: Row(
                children: [
                  for (final chip in filterChips)
                    Padding(
                      padding: const EdgeInsets.only(right: 6),
                      child: ChoiceChip(
                        key: ValueKey('global-search-filter-${chip.$1}'),
                        visualDensity: VisualDensity.standard,
                        materialTapTargetSize: MaterialTapTargetSize.padded,
                        showCheckmark: false,
                        shape: const StadiumBorder(),
                        label: Text(
                          chip.$2,
                          style: const TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.w600,
                            fontFeatures: [FontFeature.tabularFigures()],
                          ),
                        ),
                        selected: _typeFilter == chip.$1,
                        onSelected: (_) =>
                            setState(() => _typeFilter = chip.$1),
                      ),
                    ),
                ],
              ),
            ),
          ),
          const Divider(height: 1),
          Expanded(
            child: !hasVisibleHits
                ? Center(
                    child: Padding(
                      padding: const EdgeInsets.all(24),
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          KubaiDuoIcon(
                            KubaiIconName.search,
                            size: 32,
                            color: mutedColor,
                          ),
                          const SizedBox(height: 10),
                          Text(
                            query.isEmpty
                                ? s.t(
                                    '표시할 검색 결과가 없습니다.',
                                    'No items available to search.',
                                  )
                                : s.t(
                                    '"${_queryCtrl.text.trim()}"에 대한 검색 결과가 없습니다.',
                                    'No results for "${_queryCtrl.text.trim()}".',
                                  ),
                            textAlign: TextAlign.center,
                            style: TextStyle(fontSize: 13.5, color: mutedColor),
                          ),
                          if (query.isNotEmpty) ...[
                            const SizedBox(height: 12),
                            OutlinedButton.icon(
                              style: OutlinedButton.styleFrom(
                                minimumSize: const Size(48, 48),
                                visualDensity: VisualDensity.standard,
                              ),
                              onPressed: () {
                                _queryCtrl.clear();
                                setState(() => _typeFilter = 'all');
                              },
                              icon: const Icon(Icons.clear_rounded, size: 17),
                              label: Text(s.t('검색 초기화', 'Clear search')),
                            ),
                          ],
                        ],
                      ),
                    ),
                  )
                : ListView(
                    padding: const EdgeInsets.only(bottom: 16),
                    children: [
                      if (visibleRooms.isNotEmpty) ...[
                        _buildSectionLabel(
                          context,
                          s.t('대화방', 'Rooms'),
                          roomHits.length,
                          accentFg,
                        ),
                        KubaiMenuCard(
                          margin: const EdgeInsets.symmetric(
                            horizontal: 14,
                            vertical: 4,
                          ),
                          children: [
                            for (final rid in visibleRooms)
                              KubaiMenuRow(
                                key: ValueKey('global-search-room-$rid'),
                                icon: rid.startsWith('task:')
                                    ? KubaiIconName.board
                                    : KubaiIconName.chat,
                                accentColor: accentFg,
                                label: c.roomTitle(rid),
                                subtitle:
                                    c.latestMessageForRoom(rid)?.text.trim() ??
                                    rid,
                                trailing: KubaiDuoIcon(
                                  KubaiIconName.chevron,
                                  size: 16,
                                  color: mutedColor,
                                ),
                                onTap: () => Navigator.of(
                                  context,
                                ).pop(_OpenRoomSheetAction(rid)),
                              ),
                          ],
                        ),
                      ],
                      if (visibleMessages.isNotEmpty) ...[
                        _buildSectionLabel(
                          context,
                          s.t('메시지', 'Messages'),
                          msgHits.length,
                          isDark ? AppColors.cyan : AppColors.cyanLightText,
                        ),
                        KubaiMenuCard(
                          margin: const EdgeInsets.symmetric(
                            horizontal: 14,
                            vertical: 4,
                          ),
                          children: [
                            for (final hit in visibleMessages)
                              KubaiMenuRow(
                                key: ValueKey(
                                  'global-search-msg-${hit.roomId}-${hit.message.id}',
                                ),
                                icon: KubaiIconName.chat,
                                accentColor: isDark
                                    ? AppColors.cyan
                                    : AppColors.cyanLightText,
                                label: hit.message.text.trim().isNotEmpty
                                    ? hit.message.text.trim()
                                    : s.t(
                                        '첨부파일 ${hit.message.attachments.length}개',
                                        '${hit.message.attachments.length} attachment(s)',
                                      ),
                                subtitle:
                                    '${c.senderLabelFor(hit.message)} · ${c.roomTitle(hit.roomId)}',
                                trailing: KubaiDuoIcon(
                                  KubaiIconName.chevron,
                                  size: 16,
                                  color: mutedColor,
                                ),
                                onTap: () => Navigator.of(context).pop(
                                  _OpenRoomSheetAction(
                                    hit.roomId,
                                    jumpMessageId: hit.message.id,
                                  ),
                                ),
                              ),
                          ],
                        ),
                      ],
                      if (visibleTasks.isNotEmpty) ...[
                        _buildSectionLabel(
                          context,
                          s.t('업무', 'Tasks'),
                          taskHits.length,
                          AppColors.amberTextFor(Theme.of(context).brightness),
                        ),
                        KubaiMenuCard(
                          margin: const EdgeInsets.symmetric(
                            horizontal: 14,
                            vertical: 4,
                          ),
                          children: [
                            for (final task in visibleTasks)
                              KubaiMenuRow(
                                key: ValueKey('global-search-task-${task.id}'),
                                icon: task.status == 'done'
                                    ? KubaiIconName.check
                                    : KubaiIconName.board,
                                accentColor: task.status == 'done'
                                    ? (isDark
                                          ? AppColors.emerald
                                          : AppColors.emeraldLightText)
                                    : AppColors.amberTextFor(
                                        Theme.of(context).brightness,
                                      ),
                                label: '#${task.id} ${task.title}',
                                subtitle: [
                                  task.status,
                                  if (task.priority.toLowerCase() == 'high')
                                    s.t('긴급', 'High'),
                                  if (task.assignees.isNotEmpty)
                                    task.assignees
                                        .map((id) => '@${c.peerLabelById(id)}')
                                        .join(', '),
                                ].join(' · '),
                                trailing: KubaiDuoIcon(
                                  KubaiIconName.chevron,
                                  size: 16,
                                  color: mutedColor,
                                ),
                                onTap: () => Navigator.of(
                                  context,
                                ).pop(const _OpenTabSheetAction(1)),
                              ),
                          ],
                        ),
                      ],
                      if (visiblePeers.isNotEmpty) ...[
                        _buildSectionLabel(
                          context,
                          s.t('봇', 'Bots'),
                          peerHits.length,
                          isDark
                              ? AppColors.emerald
                              : AppColors.emeraldLightText,
                        ),
                        KubaiMenuCard(
                          margin: const EdgeInsets.symmetric(
                            horizontal: 14,
                            vertical: 4,
                          ),
                          children: [
                            for (final peer in visiblePeers)
                              KubaiMenuRow(
                                key: ValueKey('global-search-bot-${peer.id}'),
                                icon: KubaiIconName.bot,
                                accentColor: peer.isOnline
                                    ? (isDark
                                          ? AppColors.emerald
                                          : AppColors.emeraldLightText)
                                    : mutedColor,
                                label: peer.label,
                                subtitle: peer.summary.trim().isNotEmpty
                                    ? peer.summary.trim()
                                    : (peer.isOnline
                                          ? s.t('온라인', 'Online')
                                          : s.t('오프라인', 'Offline')),
                                trailing: KubaiDuoIcon(
                                  KubaiIconName.chevron,
                                  size: 16,
                                  color: mutedColor,
                                ),
                                onTap: () => Navigator.of(context).pop(
                                  _OpenRoomSheetAction('direct:${peer.id}'),
                                ),
                              ),
                          ],
                        ),
                      ],
                    ],
                  ),
          ),
        ],
      ),
    );
  }
}

class _CeoInboxSheet extends StatefulWidget {
  const _CeoInboxSheet({required this.controller});

  final HubController controller;

  @override
  State<_CeoInboxSheet> createState() => _CeoInboxSheetState();
}

class _CeoInboxSheetState extends State<_CeoInboxSheet> {
  String _lane = 'decide';
  final Set<int> _decisionInFlight = <int>{};

  int _countForLane(CeoInboxCounts counts, String lane) => switch (lane) {
    'decide' => counts.decide,
    'unblock' => counts.unblock,
    'respond' => counts.respond,
    'activity' => counts.activity,
    _ => 0,
  };

  Future<void> _refreshInbox() async {
    final s = AppStrings.of(context, widget.controller);
    try {
      await widget.controller.refreshInbox(silent: false);
    } catch (_) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            content: Text(
              s.t('인박스를 새로고침하지 못했습니다.', 'Could not refresh the inbox.'),
            ),
          ),
        );
    }
  }

  Future<void> _decide(
    CeoInboxDecideItem item, {
    required String decision,
    String? note,
    String? selectedOption,
  }) async {
    if (_decisionInFlight.contains(item.id)) return;
    setState(() => _decisionInFlight.add(item.id));
    final s = AppStrings.of(context, widget.controller);
    try {
      await widget.controller.decideApproval(
        item.id,
        decision: decision,
        note: note,
        selectedOption: selectedOption,
      );
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(content: Text(s.t('결정을 반영했습니다.', 'Decision recorded.'))),
        );
    } catch (_) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            content: Text(
              s.t(
                '결정을 반영하지 못했습니다. 다시 시도해 주세요.',
                'Could not record the decision. Please try again.',
              ),
            ),
          ),
        );
    } finally {
      if (mounted) {
        setState(() => _decisionInFlight.remove(item.id));
      }
    }
  }

  Future<void> _promptRevise(CeoInboxDecideItem item) async {
    final note = await showDialog<String>(
      context: context,
      builder: (_) => _CeoInboxReviseDialog(controller: widget.controller),
    );
    final trimmed = note?.trim() ?? '';
    if (trimmed.isEmpty) return;
    await _decide(item, decision: 'revised', note: trimmed);
  }

  Widget _laneEmpty(
    BuildContext context,
    AppStrings s,
    String title,
    String body,
  ) {
    final cs = Theme.of(context).colorScheme;
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(
              Icons.inbox_outlined,
              size: 34,
              color: cs.onSurface.withValues(alpha: 0.56),
            ),
            const SizedBox(height: 10),
            Text(
              title,
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700),
            ),
            const SizedBox(height: 4),
            Text(
              body,
              textAlign: TextAlign.center,
              style: TextStyle(
                fontSize: 12.5,
                color: cs.onSurface.withValues(alpha: 0.68),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _decisionCard(
    BuildContext context,
    AppStrings s,
    CeoInboxDecideItem item,
  ) {
    final cs = Theme.of(context).colorScheme;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final busy = _decisionInFlight.contains(item.id);
    final requester = item.requesterAlias.trim().isNotEmpty
        ? item.requesterAlias.trim()
        : item.requesterId.trim();
    return Container(
      key: ValueKey('ceo-inbox-decide-item-${item.id}'),
      margin: const EdgeInsets.symmetric(horizontal: 14, vertical: 5),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: isDark ? AppColors.darkCard : AppColors.lightCard,
        borderRadius: BorderRadius.circular(AppRadius.md),
        border: Border.all(
          color: cs.outlineVariant.withValues(alpha: isDark ? 0.52 : 0.9),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Text(
                  item.title.trim().isNotEmpty
                      ? item.title.trim()
                      : s.t('승인 요청 #${item.id}', 'Approval #${item.id}'),
                  style: const TextStyle(
                    fontSize: 14,
                    fontWeight: FontWeight.w800,
                    height: 1.2,
                  ),
                ),
              ),
              if (busy)
                const Padding(
                  padding: EdgeInsets.only(left: 8, top: 2),
                  child: SizedBox(
                    width: 16,
                    height: 16,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  ),
                ),
            ],
          ),
          if (item.summary.trim().isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              item.summary.trim(),
              style: TextStyle(
                fontSize: 12.5,
                height: 1.35,
                color: cs.onSurface.withValues(alpha: 0.76),
              ),
            ),
          ],
          const SizedBox(height: 6),
          Text(
            [
              if (requester.isNotEmpty) '@$requester',
              if (item.sourceRoomLabel?.trim().isNotEmpty == true)
                item.sourceRoomLabel!.trim(),
              item.status,
            ].join(' · '),
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(
              fontSize: 11.5,
              color: cs.onSurface.withValues(alpha: 0.62),
            ),
          ),
          if (item.options.isNotEmpty) ...[
            const SizedBox(height: 10),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                for (final opt in item.options)
                  ActionChip(
                    key: ValueKey('ceo-inbox-option-${item.id}-$opt'),
                    label: Text(opt),
                    onPressed: busy
                        ? null
                        : () => unawaited(
                            _decide(
                              item,
                              decision: 'approved',
                              selectedOption: opt,
                            ),
                          ),
                  ),
              ],
            ),
          ],
          const SizedBox(height: 10),
          Wrap(
            spacing: 6,
            runSpacing: 4,
            children: [
              FilledButton.tonalIcon(
                key: ValueKey('ceo-inbox-approve-${item.id}'),
                style: FilledButton.styleFrom(
                  minimumSize: const Size(48, 40),
                  visualDensity: VisualDensity.compact,
                ),
                onPressed: busy
                    ? null
                    : () => unawaited(_decide(item, decision: 'approved')),
                icon: const Icon(Icons.check_rounded, size: 17),
                label: Text(s.t('승인', 'Approve')),
              ),
              TextButton.icon(
                key: ValueKey('ceo-inbox-reject-${item.id}'),
                style: TextButton.styleFrom(
                  minimumSize: const Size(48, 40),
                  visualDensity: VisualDensity.compact,
                ),
                onPressed: busy
                    ? null
                    : () => unawaited(_decide(item, decision: 'rejected')),
                icon: const Icon(Icons.close_rounded, size: 17),
                label: Text(s.t('거절', 'Reject')),
              ),
              TextButton.icon(
                key: ValueKey('ceo-inbox-revise-${item.id}'),
                style: TextButton.styleFrom(
                  minimumSize: const Size(48, 40),
                  visualDensity: VisualDensity.compact,
                ),
                onPressed: busy ? null : () => unawaited(_promptRevise(item)),
                icon: const Icon(Icons.edit_note_rounded, size: 18),
                label: Text(s.t('수정', 'Revise')),
              ),
            ],
          ),
        ],
      ),
    );
  }

  String _unblockReasonLabel(AppStrings s, String reason) => switch (reason) {
    'review' => s.t('검토 필요', 'Review needed'),
    'overdue' => s.t('기한 초과', 'Overdue'),
    'wakeup_max_reached' => s.t('재확인 한도 도달', 'Wakeup limit reached'),
    _ => reason,
  };

  Widget _unblockCard(
    BuildContext context,
    AppStrings s,
    CeoInboxUnblockItem item,
  ) {
    final cs = Theme.of(context).colorScheme;
    final isSchedule = item.kind == 'schedule';
    final owner = item.ownerAlias.trim().isNotEmpty
        ? item.ownerAlias.trim()
        : item.ownerId.trim();
    return Card(
      key: ValueKey('ceo-inbox-unblock-card-${item.kind}-${item.id}'),
      margin: const EdgeInsets.symmetric(horizontal: 14, vertical: 5),
      child: ListTile(
        key: ValueKey('ceo-inbox-unblock-${item.kind}-${item.id}'),
        leading: Icon(
          isSchedule ? Icons.event_repeat_rounded : Icons.view_kanban_outlined,
        ),
        title: Text(
          '#${item.id} ${item.title}',
          maxLines: 2,
          overflow: TextOverflow.ellipsis,
          style: const TextStyle(fontWeight: FontWeight.w700),
        ),
        subtitle: Text(
          [
            if (owner.isNotEmpty) '@$owner',
            _unblockReasonLabel(s, item.reason),
            if ((item.dueAt ?? '').trim().isNotEmpty)
              '${s.t('기한', 'Due')}: ${item.dueAt!.trim()}',
          ].join(' · '),
        ),
        trailing: Icon(
          Icons.chevron_right_rounded,
          color: cs.onSurface.withValues(alpha: 0.58),
        ),
        onTap: () => Navigator.of(context).pop(
          isSchedule
              ? const _OpenBoardIntentSheetAction(openScheduleMode: true)
              : _OpenBoardIntentSheetAction(taskId: item.id),
        ),
      ),
    );
  }

  Widget _respondCard(
    BuildContext context,
    AppStrings s,
    CeoInboxRespondItem item,
  ) {
    final cs = Theme.of(context).colorScheme;
    final roomId = item.roomId.trim();
    final peerId = item.peerId.trim();
    final targetRoom = roomId.isNotEmpty
        ? roomId
        : (peerId.isNotEmpty ? 'direct:$peerId' : '');
    final peer = item.peerAlias.trim().isNotEmpty
        ? item.peerAlias.trim()
        : peerId;
    return Card(
      key: ValueKey('ceo-inbox-respond-card-${item.key}'),
      margin: const EdgeInsets.symmetric(horizontal: 14, vertical: 5),
      child: ListTile(
        key: ValueKey('ceo-inbox-respond-${item.key}'),
        leading: const Icon(Icons.mark_chat_unread_outlined),
        title: Text(
          peer.isEmpty ? s.t('알 수 없는 발신자', 'Unknown sender') : '@$peer',
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: const TextStyle(fontWeight: FontWeight.w700),
        ),
        subtitle: Text(
          [
            s.t('미답신 ${item.count}개', '${item.count} unanswered'),
            if (item.preview.trim().isNotEmpty) item.preview.trim(),
          ].join(' · '),
          maxLines: 2,
          overflow: TextOverflow.ellipsis,
        ),
        trailing: Icon(
          Icons.chevron_right_rounded,
          color: cs.onSurface.withValues(alpha: 0.58),
        ),
        onTap: targetRoom.isEmpty
            ? null
            : () => Navigator.of(context).pop(
                _OpenInboxRoomSheetAction(
                  targetRoom,
                  jumpMessageId: item.oldestMessageId,
                ),
              ),
      ),
    );
  }

  Widget _activityCard(
    BuildContext context,
    AppStrings s,
    CeoInboxActivityItem item,
  ) {
    final cs = Theme.of(context).colorScheme;
    final actor = item.actorAlias.trim().isNotEmpty
        ? item.actorAlias.trim()
        : item.actorId.trim();
    return Card(
      key: ValueKey('ceo-inbox-activity-card-${item.key}'),
      margin: const EdgeInsets.symmetric(horizontal: 14, vertical: 5),
      child: ListTile(
        key: ValueKey('ceo-inbox-activity-${item.key}'),
        enabled: false,
        leading: Icon(
          item.kind == 'approval'
              ? Icons.verified_outlined
              : Icons.task_alt_rounded,
        ),
        title: Text(
          '#${item.id} ${item.title}',
          maxLines: 2,
          overflow: TextOverflow.ellipsis,
          style: const TextStyle(fontWeight: FontWeight.w700),
        ),
        subtitle: Text(
          [
            if (actor.isNotEmpty) '@$actor',
            item.status,
            if (item.at.trim().isNotEmpty) item.at.trim(),
          ].join(' · '),
          style: TextStyle(color: cs.onSurface.withValues(alpha: 0.68)),
        ),
      ),
    );
  }

  Widget _buildLaneBody(
    BuildContext context,
    AppStrings s,
    CeoInboxSnapshot? snapshot,
  ) {
    if (snapshot == null) {
      if (widget.controller.inboxLoading) {
        return const Center(child: CircularProgressIndicator());
      }
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                s.t('인박스를 아직 불러오지 못했습니다.', 'The inbox has not loaded yet.'),
                textAlign: TextAlign.center,
                style: const TextStyle(fontWeight: FontWeight.w700),
              ),
              const SizedBox(height: 10),
              FilledButton.tonal(
                key: const Key('ceo-inbox-retry-btn'),
                onPressed: () => unawaited(_refreshInbox()),
                child: Text(s.t('다시 시도', 'Retry')),
              ),
            ],
          ),
        ),
      );
    }

    switch (_lane) {
      case 'decide':
        if (snapshot.decide.isEmpty) {
          return _laneEmpty(
            context,
            s,
            s.t('결정할 항목이 없습니다.', 'Nothing to decide.'),
            s.t(
              '새 승인 요청이 도착하면 여기에 표시됩니다.',
              'New approval requests will appear here.',
            ),
          );
        }
        return ListView(
          padding: const EdgeInsets.only(bottom: 16),
          children: [
            for (final item in snapshot.decide) _decisionCard(context, s, item),
          ],
        );
      case 'unblock':
        if (snapshot.unblock.isEmpty) {
          return _laneEmpty(
            context,
            s,
            s.t('막힌 항목이 없습니다.', 'Nothing is blocked.'),
            s.t(
              '검토·기한 초과·일정 정체 항목이 생기면 여기에 표시됩니다.',
              'Review, overdue, and stalled schedule items will appear here.',
            ),
          );
        }
        return ListView(
          padding: const EdgeInsets.only(bottom: 16),
          children: [
            for (final item in snapshot.unblock) _unblockCard(context, s, item),
          ],
        );
      case 'respond':
        if (snapshot.respond.isEmpty) {
          return _laneEmpty(
            context,
            s,
            s.t('회신할 메시지가 없습니다.', 'No messages need a reply.'),
            s.t(
              '봇의 미답신 메시지가 생기면 여기에 표시됩니다.',
              'Unanswered bot messages will appear here.',
            ),
          );
        }
        return ListView(
          padding: const EdgeInsets.only(bottom: 16),
          children: [
            for (final item in snapshot.respond) _respondCard(context, s, item),
          ],
        );
      case 'activity':
        if (snapshot.activity.isEmpty) {
          return _laneEmpty(
            context,
            s,
            s.t('최근 활동이 없습니다.', 'No recent activity.'),
            s.t(
              '처리된 승인과 완료된 업무가 여기에 표시됩니다.',
              'Resolved approvals and completed tasks will appear here.',
            ),
          );
        }
        return ListView(
          padding: const EdgeInsets.only(bottom: 16),
          children: [
            for (final item in snapshot.activity)
              _activityCard(context, s, item),
          ],
        );
    }
    return const SizedBox.shrink();
  }

  @override
  Widget build(BuildContext context) {
    final c = widget.controller;
    final s = AppStrings.of(context, c);
    final cs = Theme.of(context).colorScheme;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final maxHeight = MediaQuery.sizeOf(context).height * 0.86;
    final lanes = <(String, String)>[
      ('decide', s.t('결정', 'Decide')),
      ('unblock', s.t('막힘', 'Unblock')),
      ('respond', s.t('회신', 'Respond')),
      ('activity', s.t('활동', 'Activity')),
    ];

    return AnimatedBuilder(
      animation: c,
      builder: (context, _) {
        final snapshot = c.inbox;
        final counts =
            snapshot?.counts ??
            const CeoInboxCounts(
              decide: 0,
              unblock: 0,
              respond: 0,
              activity: 0,
              totalAction: 0,
            );
        return SizedBox(
          key: const Key('ceo-inbox-sheet'),
          height: maxHeight,
          child: Column(
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 10, 6, 2),
                child: KubaiSheetHeader(
                  title: s.t('CEO 결정 인박스', 'CEO Decision Inbox'),
                  subtitle: snapshot == null
                      ? s.t(
                          '결정이 필요한 일부터 먼저 정리합니다.',
                          'Decision-needed work first.',
                        )
                      : snapshot.isFallback
                      ? s.t(
                          '이 허브는 인박스 API가 없어 로컬 요약을 표시합니다.',
                          'This hub lacks the inbox API; showing a local summary.',
                        )
                      : s.t(
                          '결정이 필요한 일부터 먼저 정리합니다.',
                          'Decision-needed work first.',
                        ),
                  icon: KubaiIconName.shield,
                  accentColor: isDark
                      ? AppColors.teal
                      : AppColors.chatUnreadLight,
                  closeButtonKey: const Key('ceo-inbox-close-btn'),
                  closeTooltip: s.t('닫기', 'Close'),
                  onClose: () => Navigator.of(context).pop(),
                ),
              ),
              SizedBox(
                height: 54,
                child: ListView(
                  scrollDirection: Axis.horizontal,
                  padding: const EdgeInsets.symmetric(
                    horizontal: 14,
                    vertical: 5,
                  ),
                  children: [
                    for (final lane in lanes)
                      Padding(
                        padding: const EdgeInsets.only(right: 6),
                        child: ChoiceChip(
                          key: ValueKey('ceo-inbox-tab-${lane.$1}'),
                          selected: _lane == lane.$1,
                          showCheckmark: false,
                          materialTapTargetSize:
                              MaterialTapTargetSize.shrinkWrap,
                          visualDensity: VisualDensity.compact,
                          onSelected: (_) => setState(() => _lane = lane.$1),
                          label: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Text(lane.$2),
                              const SizedBox(width: 5),
                              Container(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 5,
                                  vertical: 1,
                                ),
                                decoration: BoxDecoration(
                                  color:
                                      (_lane == lane.$1
                                              ? cs.primary
                                              : cs.onSurface)
                                          .withValues(alpha: 0.12),
                                  borderRadius: BorderRadius.circular(999),
                                ),
                                child: Text(
                                  '${_countForLane(counts, lane.$1)}',
                                  key: ValueKey('ceo-inbox-count-${lane.$1}'),
                                  style: TextStyle(
                                    fontSize: 10.5,
                                    fontWeight: FontWeight.w800,
                                    fontFeatures: const [
                                      FontFeature.tabularFigures(),
                                    ],
                                    color: _lane == lane.$1
                                        ? cs.primary
                                        : cs.onSurface.withValues(alpha: 0.72),
                                  ),
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                  ],
                ),
              ),
              const Divider(height: 1),
              Expanded(child: _buildLaneBody(context, s, snapshot)),
            ],
          ),
        );
      },
    );
  }
}

class _CeoInboxReviseDialog extends StatefulWidget {
  const _CeoInboxReviseDialog({required this.controller});

  final HubController controller;

  @override
  State<_CeoInboxReviseDialog> createState() => _CeoInboxReviseDialogState();
}

class _CeoInboxReviseDialogState extends State<_CeoInboxReviseDialog> {
  final TextEditingController _noteCtrl = TextEditingController();

  @override
  void dispose() {
    _noteCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final blank = _noteCtrl.text.trim().isEmpty;
    return AlertDialog(
      title: Text(s.t('수정 요청', 'Request Revision')),
      content: TextField(
        key: const Key('ceo-inbox-revise-note'),
        controller: _noteCtrl,
        autofocus: true,
        minLines: 2,
        maxLines: 4,
        onChanged: (_) => setState(() {}),
        decoration: InputDecoration(
          labelText: s.t('수정 메모', 'Revision note'),
          hintText: s.t(
            '어떻게 수정해야 하는지 입력해 주세요.',
            'Describe what should be revised.',
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: Text(s.t('취소', 'Cancel')),
        ),
        FilledButton(
          key: const Key('ceo-inbox-revise-submit'),
          onPressed: blank
              ? null
              : () => Navigator.of(context).pop(_noteCtrl.text),
          child: Text(s.t('수정 요청', 'Request Revision')),
        ),
      ],
    );
  }
}

class _ActivityCenterSheet extends StatefulWidget {
  const _ActivityCenterSheet({required this.controller});

  final HubController controller;

  @override
  State<_ActivityCenterSheet> createState() => _ActivityCenterSheetState();
}

class _ActivityCenterSheetState extends State<_ActivityCenterSheet> {
  String _filter = 'all';

  List<TaskItem> _recentTasks(HubController c) {
    final items = List<TaskItem>.from(c.tasks);
    DateTime? parseTs(TaskItem t) {
      final raw = t.updatedAt.trim().isNotEmpty
          ? t.updatedAt.trim()
          : t.createdAt.trim();
      return raw.isEmpty ? null : DateTime.tryParse(raw);
    }

    items.sort((a, b) {
      final aDone = normalizeTaskStatus(a.status) == 'done';
      final bDone = normalizeTaskStatus(b.status) == 'done';
      if (aDone != bDone) return aDone ? 1 : -1;
      final ta = parseTs(a);
      final tb = parseTs(b);
      if (ta != null && tb != null) {
        final cmp = tb.compareTo(ta);
        if (cmp != 0) return cmp;
      } else if (ta != null) {
        return -1;
      } else if (tb != null) {
        return 1;
      }
      return b.id.compareTo(a.id);
    });
    return items.take(15).toList();
  }

  List<String> _activeRooms(HubController c) {
    final ids = c.allRoomIds.where((rid) {
      if (rid == 'history') return false;
      final unread = c.unreadCountForRoom(rid);
      final typing = c.typingPeersForRoom(rid);
      final latest = c.latestMessageForRoom(rid);
      return unread > 0 || typing.isNotEmpty || latest != null;
    }).toList();
    ids.sort((a, b) {
      final ua = c.unreadCountForRoom(a);
      final ub = c.unreadCountForRoom(b);
      if (ua != ub) return ub.compareTo(ua);
      final ta = c.typingPeersForRoom(a).isNotEmpty ? 1 : 0;
      final tb = c.typingPeersForRoom(b).isNotEmpty ? 1 : 0;
      if (ta != tb) return tb.compareTo(ta);
      final ma = c.latestMessageForRoom(a)?.id ?? 0;
      final mb = c.latestMessageForRoom(b)?.id ?? 0;
      if (ma != mb) return mb.compareTo(ma);
      return a.compareTo(b);
    });
    return ids.take(15).toList();
  }

  Widget _buildSectionHeader(
    BuildContext context,
    String title,
    int count,
    Color accent,
  ) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 10, 16, 4),
      child: Row(
        children: [
          Flexible(
            child: Text(
              title,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w700,
                color: accent,
              ),
            ),
          ),
          const SizedBox(width: 6),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
            decoration: BoxDecoration(
              color: accent.withValues(alpha: 0.14),
              borderRadius: BorderRadius.circular(999),
            ),
            child: Text(
              '$count',
              style: TextStyle(
                fontSize: 10.5,
                fontWeight: FontWeight.w700,
                fontFeatures: const [FontFeature.tabularFigures()],
                color: accent,
              ),
            ),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final c = widget.controller;
    final s = AppStrings.of(context, c);
    final cs = Theme.of(context).colorScheme;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final accentFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final amberFg = AppColors.amberTextFor(Theme.of(context).brightness);
    final cyanFg = isDark ? AppColors.cyan : AppColors.cyanLightText;
    final emeraldFg = isDark ? AppColors.emerald : AppColors.emeraldLightText;
    final mutedColor = cs.onSurface.withValues(alpha: isDark ? 0.76 : 0.72);
    final maxHeight = MediaQuery.sizeOf(context).height * 0.84;

    return AnimatedBuilder(
      animation: c,
      builder: (context, _) {
        final approvals = c.pendingApprovals;
        final recentTasks = _recentTasks(c);
        final activeRooms = _activeRooms(c);
        final totalCount =
            approvals.length + recentTasks.length + activeRooms.length;

        final showApprovals = _filter == 'all' || _filter == 'approvals';
        final showTasks = _filter == 'all' || _filter == 'tasks';
        final showRooms = _filter == 'all' || _filter == 'rooms';

        final visibleApprovals = showApprovals
            ? approvals
            : const <HumanApproval>[];
        final visibleTasks = showTasks ? recentTasks : const <TaskItem>[];
        final visibleRooms = showRooms ? activeRooms : const <String>[];
        final hasAnyVisible =
            visibleApprovals.isNotEmpty ||
            visibleTasks.isNotEmpty ||
            visibleRooms.isNotEmpty;

        final filters = <(String, String)>[
          ('all', s.t('전체 ($totalCount)', 'All ($totalCount)')),
          (
            'approvals',
            s.t('승인 (${approvals.length})', 'Approvals (${approvals.length})'),
          ),
          (
            'tasks',
            s.t('업무 (${recentTasks.length})', 'Tasks (${recentTasks.length})'),
          ),
          (
            'rooms',
            s.t('대화방 (${activeRooms.length})', 'Rooms (${activeRooms.length})'),
          ),
        ];

        return SizedBox(
          key: const Key('activity-center-sheet'),
          height: maxHeight,
          child: Column(
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 10, 6, 4),
                child: KubaiSheetHeader(
                  title: s.t('활동 및 알림 센터', 'Activity Center'),
                  icon: KubaiIconName.bell,
                  accentColor: accentFg,
                  closeButtonKey: const Key('activity-center-close-btn'),
                  closeTooltip: s.t('닫기', 'Close'),
                  onClose: () => Navigator.of(context).pop(),
                ),
              ),
              ConstrainedBox(
                constraints: const BoxConstraints(minHeight: 52),
                child: SingleChildScrollView(
                  scrollDirection: Axis.horizontal,
                  padding: const EdgeInsets.symmetric(
                    horizontal: 16,
                    vertical: 2,
                  ),
                  child: Row(
                    children: [
                      for (final f in filters)
                        Padding(
                          padding: const EdgeInsets.only(right: 6),
                          child: ChoiceChip(
                            key: ValueKey('activity-filter-${f.$1}'),
                            visualDensity: VisualDensity.standard,
                            materialTapTargetSize: MaterialTapTargetSize.padded,
                            showCheckmark: false,
                            shape: const StadiumBorder(),
                            label: Text(
                              f.$2,
                              style: const TextStyle(
                                fontSize: 12,
                                fontWeight: FontWeight.w600,
                                fontFeatures: [FontFeature.tabularFigures()],
                              ),
                            ),
                            selected: _filter == f.$1,
                            onSelected: (_) => setState(() => _filter = f.$1),
                          ),
                        ),
                    ],
                  ),
                ),
              ),
              const Divider(height: 1),
              Expanded(
                child: !hasAnyVisible
                    ? Center(
                        child: Padding(
                          padding: const EdgeInsets.all(24),
                          child: Column(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              KubaiDuoIcon(
                                KubaiIconName.bellOff,
                                size: 32,
                                color: mutedColor,
                              ),
                              const SizedBox(height: 10),
                              Text(
                                s.t(
                                  '표시할 최근 활동이 없습니다.',
                                  'No recent activity to show.',
                                ),
                                textAlign: TextAlign.center,
                                style: TextStyle(
                                  fontSize: 13.5,
                                  color: mutedColor,
                                ),
                              ),
                            ],
                          ),
                        ),
                      )
                    : ListView(
                        padding: const EdgeInsets.only(bottom: 16),
                        children: [
                          if (visibleApprovals.isNotEmpty) ...[
                            _buildSectionHeader(
                              context,
                              s.t('승인 대기', 'Pending Approvals'),
                              approvals.length,
                              amberFg,
                            ),
                            KubaiMenuCard(
                              margin: const EdgeInsets.symmetric(
                                horizontal: 14,
                                vertical: 4,
                              ),
                              children: [
                                for (final approval in visibleApprovals)
                                  KubaiMenuRow(
                                    key: ValueKey(
                                      'activity-approval-${approval.id}',
                                    ),
                                    icon: KubaiIconName.shield,
                                    accentColor: amberFg,
                                    semanticLabel:
                                        '${approval.title}, ${approval.requesterAlias}',
                                    label: approval.title.trim().isNotEmpty
                                        ? approval.title.trim()
                                        : s.t(
                                            '승인 요청 #${approval.id}',
                                            'Approval #${approval.id}',
                                          ),
                                    subtitle: [
                                      if (approval.requesterAlias
                                          .trim()
                                          .isNotEmpty)
                                        approval.requesterAlias.trim()
                                      else
                                        approval.requesterId,
                                      if (approval.summary.trim().isNotEmpty)
                                        approval.summary.trim(),
                                    ].join(' · '),
                                    trailing: KubaiDuoIcon(
                                      KubaiIconName.chevron,
                                      size: 16,
                                      color: mutedColor,
                                    ),
                                    onTap: () {
                                      final targetRoom =
                                          approval.sourceRoomId
                                              .trim()
                                              .isNotEmpty
                                          ? approval.sourceRoomId.trim()
                                          : 'direct:${approval.requesterId}';
                                      Navigator.of(context).pop(
                                        _OpenRoomSheetAction(
                                          targetRoom,
                                          jumpMessageId:
                                              approval.sourceMessageId,
                                        ),
                                      );
                                    },
                                  ),
                              ],
                            ),
                          ],
                          if (visibleTasks.isNotEmpty) ...[
                            _buildSectionHeader(
                              context,
                              s.t('최근 업무', 'Recent Tasks'),
                              recentTasks.length,
                              cyanFg,
                            ),
                            KubaiMenuCard(
                              margin: const EdgeInsets.symmetric(
                                horizontal: 14,
                                vertical: 4,
                              ),
                              children: [
                                for (final task in visibleTasks)
                                  KubaiMenuRow(
                                    key: ValueKey('activity-task-${task.id}'),
                                    icon:
                                        normalizeTaskStatus(task.status) ==
                                            'done'
                                        ? KubaiIconName.check
                                        : KubaiIconName.board,
                                    accentColor:
                                        normalizeTaskStatus(task.status) ==
                                            'done'
                                        ? emeraldFg
                                        : cyanFg,
                                    semanticLabel: '#${task.id} ${task.title}',
                                    label: '#${task.id} ${task.title}',
                                    subtitle: [
                                      normalizeTaskStatus(task.status),
                                      if (normalizeTaskPriority(
                                            task.priority,
                                          ) ==
                                          'high')
                                        s.t('긴급', 'High'),
                                      if (task.assignees.isNotEmpty)
                                        task.assignees
                                            .map(
                                              (id) => '@${c.peerLabelById(id)}',
                                            )
                                            .join(', '),
                                    ].join(' · '),
                                    trailing: KubaiDuoIcon(
                                      KubaiIconName.chevron,
                                      size: 16,
                                      color: mutedColor,
                                    ),
                                    onTap: () => Navigator.of(
                                      context,
                                    ).pop(const _OpenTabSheetAction(1)),
                                  ),
                              ],
                            ),
                          ],
                          if (visibleRooms.isNotEmpty) ...[
                            _buildSectionHeader(
                              context,
                              s.t('활성 대화방', 'Active Rooms'),
                              activeRooms.length,
                              accentFg,
                            ),
                            KubaiMenuCard(
                              margin: const EdgeInsets.symmetric(
                                horizontal: 14,
                                vertical: 4,
                              ),
                              children: [
                                for (final rid in visibleRooms)
                                  Builder(
                                    builder: (context) {
                                      final unread = c.unreadCountForRoom(rid);
                                      final latest = c.latestMessageForRoom(
                                        rid,
                                      );
                                      final typing = c.typingPeersForRoom(rid);
                                      final subtitleText = typing.isNotEmpty
                                          ? s.t(
                                              '${typing.first.name} 입력 중…',
                                              '${typing.first.name} typing…',
                                            )
                                          : (latest != null &&
                                                    latest.text
                                                        .trim()
                                                        .isNotEmpty
                                                ? '${c.senderLabelFor(latest)}: ${latest.text.trim()}'
                                                : rid);
                                      return KubaiMenuRow(
                                        key: ValueKey('activity-room-$rid'),
                                        icon: rid.startsWith('task:')
                                            ? KubaiIconName.board
                                            : KubaiIconName.chat,
                                        accentColor: accentFg,
                                        semanticLabel:
                                            '${c.roomTitle(rid)}, $subtitleText',
                                        label: c.roomTitle(rid),
                                        subtitle: subtitleText,
                                        trailing: unread > 0
                                            ? Container(
                                                padding:
                                                    const EdgeInsets.symmetric(
                                                      horizontal: 7,
                                                      vertical: 2,
                                                    ),
                                                decoration: BoxDecoration(
                                                  color: isDark
                                                      ? AppColors
                                                            .unreadBadgeDarkBg
                                                      : AppColors.roseLightText,
                                                  borderRadius:
                                                      BorderRadius.circular(
                                                        999,
                                                      ),
                                                ),
                                                child: Text(
                                                  unread > 99
                                                      ? '99+'
                                                      : '$unread',
                                                  style: const TextStyle(
                                                    color: AppColors
                                                        .unreadBadgeDarkFg,
                                                    fontSize: 10.5,
                                                    fontWeight: FontWeight.w700,
                                                    fontFeatures: [
                                                      FontFeature.tabularFigures(),
                                                    ],
                                                  ),
                                                ),
                                              )
                                            : KubaiDuoIcon(
                                                KubaiIconName.chevron,
                                                size: 16,
                                                color: mutedColor,
                                              ),
                                        onTap: () => Navigator.of(
                                          context,
                                        ).pop(_OpenRoomSheetAction(rid)),
                                      );
                                    },
                                  ),
                              ],
                            ),
                          ],
                        ],
                      ),
              ),
            ],
          ),
        );
      },
    );
  }
}

class _HubSwitcherSheet extends StatelessWidget {
  const _HubSwitcherSheet({required this.controller});

  final HubController controller;

  @override
  Widget build(BuildContext context) {
    final c = controller;
    final s = AppStrings.of(context, c);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final accentFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final activeId = c.activeHub?.id;
    final maxHeight = MediaQuery.sizeOf(context).height * 0.68;

    return AnimatedBuilder(
      animation: c,
      builder: (context, _) {
        final hubs = c.hubs;
        return ConstrainedBox(
          key: const ValueKey('hub-switcher-sheet'),
          constraints: BoxConstraints(maxHeight: maxHeight),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 10, 6, 4),
                child: KubaiSheetHeader(
                  title: s.t('허브 빠른 전환', 'Switch Hub'),
                  icon: KubaiIconName.hub,
                  accentColor: accentFg,
                  closeButtonKey: const ValueKey('hub-switcher-close-btn'),
                  closeTooltip: s.t('닫기', 'Close'),
                  onClose: () => Navigator.of(context).pop(),
                ),
              ),
              const Divider(height: 1),
              Flexible(
                child: hubs.isEmpty
                    ? Padding(
                        padding: const EdgeInsets.all(24),
                        child: Text(
                          s.t('저장된 허브가 없습니다.', 'No saved hubs.'),
                          textAlign: TextAlign.center,
                        ),
                      )
                    : SingleChildScrollView(
                        padding: const EdgeInsets.fromLTRB(14, 10, 14, 10),
                        child: KubaiMenuCard(
                          children: [
                            for (final hub in hubs)
                              Builder(
                                builder: (context) {
                                  final isActive = hub.id == activeId;
                                  return KubaiMenuRow(
                                    key: ValueKey(
                                      'hub-switcher-item-${hub.id}',
                                    ),
                                    icon: isActive
                                        ? KubaiIconName.check
                                        : KubaiIconName.hub,
                                    selected: isActive,
                                    accentColor: accentFg,
                                    semanticLabel: isActive
                                        ? s.t(
                                            '${hub.name}, 현재 활성 허브',
                                            '${hub.name}, active hub',
                                          )
                                        : s.t(
                                            '${hub.name} 허브로 전환',
                                            'Switch to ${hub.name}',
                                          ),
                                    label: hub.name,
                                    subtitle: hub.url,
                                    trailing: isActive
                                        ? Container(
                                            key: ValueKey(
                                              'hub-switcher-active-badge-${hub.id}',
                                            ),
                                            padding: const EdgeInsets.symmetric(
                                              horizontal: 8,
                                              vertical: 3,
                                            ),
                                            decoration: BoxDecoration(
                                              color: isDark
                                                  ? AppColors.primaryBg
                                                  : const Color(0xFFE0F5F1),
                                              borderRadius:
                                                  BorderRadius.circular(999),
                                            ),
                                            child: Text(
                                              s.t('활성', 'Active'),
                                              style: TextStyle(
                                                fontSize: 11,
                                                fontWeight: FontWeight.w700,
                                                color: isDark
                                                    ? AppColors.primaryText
                                                    : AppColors.chatUnreadLight,
                                              ),
                                            ),
                                          )
                                        : const KubaiDuoIcon(
                                            KubaiIconName.chevron,
                                            size: 16,
                                          ),
                                    onTap: () => Navigator.of(
                                      context,
                                    ).pop(_SwitchHubSheetAction(hub.id)),
                                  );
                                },
                              ),
                          ],
                        ),
                      ),
              ),
              const Divider(height: 1),
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 8, 16, 12),
                child: SizedBox(
                  width: double.infinity,
                  child: OutlinedButton.icon(
                    key: const ValueKey('hub-switcher-manage-btn'),
                    style: OutlinedButton.styleFrom(
                      minimumSize: const Size(48, 48),
                      visualDensity: VisualDensity.standard,
                      tapTargetSize: MaterialTapTargetSize.padded,
                    ),
                    onPressed: () => Navigator.of(
                      context,
                    ).pop(const _OpenTabSheetAction(2, manageSegment: 1)),
                    icon: const KubaiDuoIcon(KubaiIconName.tune, size: 18),
                    label: Text(s.t('허브 관리 열기', 'Manage Hubs')),
                  ),
                ),
              ),
            ],
          ),
        );
      },
    );
  }
}

class _TodayBriefSheet extends StatelessWidget {
  const _TodayBriefSheet({required this.controller});

  final HubController controller;

  List<String> _needsYouRooms(HubController c) {
    final out = <String>[];
    for (final rid in c.allRoomIds) {
      if (rid == 'all' || rid == 'history') continue;
      final hasApproval = c.pendingApprovalCountForRoom(rid) > 0;
      final unread = c.unreadCountForRoom(rid);
      final peer = rid.startsWith('direct:')
          ? c.peerById(rid.substring(7))
          : null;
      final waiting =
          peer?.isWaiting == true ||
          c.typingPeersForRoom(rid).any((t) => t.phase == 'waiting') ||
          c.unansweredCountForRoom(rid) > 0;
      if (hasApproval || unread > 0 || waiting) {
        out.add(rid);
      }
    }
    out.sort((a, b) {
      final aa = c.pendingApprovalCountForRoom(a);
      final ab = c.pendingApprovalCountForRoom(b);
      if (aa != ab) return ab.compareTo(aa);
      final ua = c.unreadCountForRoom(a);
      final ub = c.unreadCountForRoom(b);
      if (ua != ub) return ub.compareTo(ua);
      return a.compareTo(b);
    });
    return out;
  }

  @override
  Widget build(BuildContext context) {
    final c = controller;
    final s = AppStrings.of(context, c);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final cs = Theme.of(context).colorScheme;
    final accentFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final amberFg = AppColors.amberTextFor(Theme.of(context).brightness);
    final roseFg = isDark ? AppColors.rose : AppColors.roseLightText;
    final emeraldFg = isDark ? AppColors.emerald : AppColors.emeraldLightText;
    final mutedFg = cs.onSurface.withValues(alpha: isDark ? 0.74 : 0.70);
    final maxHeight = MediaQuery.sizeOf(context).height * 0.84;

    return AnimatedBuilder(
      animation: c,
      builder: (context, _) {
        final needsYouRooms = _needsYouRooms(c);
        final approvals = c.pendingApprovals;
        final highTasks = c.tasks
            .where(
              (t) =>
                  normalizeTaskStatus(t.status) != 'done' &&
                  normalizeTaskPriority(t.priority) == 'high',
            )
            .toList();
        final onlineBots = c.onlineBots;

        final kpis = <(Key, String, int, Color, KubaiIconName)>[
          (
            const ValueKey('brief-kpi-needs-you'),
            s.t('확인 필요 방', 'Needs You'),
            needsYouRooms.length,
            accentFg,
            KubaiIconName.chat,
          ),
          (
            const ValueKey('brief-kpi-approvals'),
            s.t('승인 대기', 'Approvals'),
            approvals.length,
            amberFg,
            KubaiIconName.shield,
          ),
          (
            const ValueKey('brief-kpi-high-tasks'),
            s.t('긴급 업무', 'High Tasks'),
            highTasks.length,
            roseFg,
            KubaiIconName.flame,
          ),
          (
            const ValueKey('brief-kpi-online-bots'),
            s.t('온라인 봇', 'Online Bots'),
            onlineBots.length,
            emeraldFg,
            KubaiIconName.bot,
          ),
        ];

        return SizedBox(
          key: const ValueKey('today-brief-sheet'),
          height: maxHeight,
          child: Column(
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 10, 6, 4),
                child: KubaiSheetHeader(
                  title: s.t('오늘의 브리핑', 'Today / Executive Brief'),
                  icon: KubaiIconName.today,
                  accentColor: accentFg,
                  closeButtonKey: const ValueKey('today-brief-close-btn'),
                  closeTooltip: s.t('닫기', 'Close'),
                  onClose: () => Navigator.of(context).pop(),
                ),
              ),
              const Divider(height: 1),
              Expanded(
                child: ListView(
                  padding: const EdgeInsets.fromLTRB(16, 12, 16, 20),
                  children: [
                    LayoutBuilder(
                      builder: (context, constraints) {
                        final cols = constraints.maxWidth >= 560 ? 4 : 2;
                        const gap = 8.0;
                        final tileWidth =
                            (constraints.maxWidth - gap * (cols - 1)) / cols;
                        return Wrap(
                          spacing: gap,
                          runSpacing: gap,
                          children: [
                            for (final kpi in kpis)
                              SizedBox(
                                width: tileWidth,
                                child: Container(
                                  key: kpi.$1,
                                  padding: const EdgeInsets.all(11),
                                  decoration: BoxDecoration(
                                    color: isDark
                                        ? AppColors.darkCard
                                        : AppColors.lightBg,
                                    borderRadius: BorderRadius.circular(14),
                                    border: Border.all(
                                      color: isDark
                                          ? AppColors.darkBorder
                                          : AppColors.lightBorder,
                                    ),
                                  ),
                                  child: Column(
                                    crossAxisAlignment:
                                        CrossAxisAlignment.start,
                                    mainAxisSize: MainAxisSize.min,
                                    children: [
                                      Row(
                                        children: [
                                          KubaiDuoIcon(
                                            kpi.$5,
                                            size: 16,
                                            color: kpi.$4,
                                            active: true,
                                          ),
                                          const SizedBox(width: 5),
                                          Expanded(
                                            child: Text(
                                              kpi.$2,
                                              maxLines: 1,
                                              overflow: TextOverflow.ellipsis,
                                              style: TextStyle(
                                                fontSize: 11.5,
                                                fontWeight: FontWeight.w600,
                                                color: mutedFg,
                                              ),
                                            ),
                                          ),
                                        ],
                                      ),
                                      const SizedBox(height: 6),
                                      Text(
                                        '${kpi.$3}',
                                        style: TextStyle(
                                          fontSize: 21,
                                          fontWeight: FontWeight.w800,
                                          fontFeatures: const [
                                            FontFeature.tabularFigures(),
                                          ],
                                          color: kpi.$4,
                                        ),
                                      ),
                                    ],
                                  ),
                                ),
                              ),
                          ],
                        );
                      },
                    ),
                    if (approvals.isNotEmpty) ...[
                      const SizedBox(height: 16),
                      Text(
                        s.t('즉시 승인 필요', 'Pending Approvals'),
                        style: TextStyle(
                          fontSize: 12.5,
                          fontWeight: FontWeight.w700,
                          color: amberFg,
                        ),
                      ),
                      const SizedBox(height: 6),
                      KubaiMenuCard(
                        children: [
                          for (final approval in approvals.take(5))
                            KubaiMenuRow(
                              key: ValueKey(
                                'brief-jump-approval-${approval.id}',
                              ),
                              icon: KubaiIconName.shield,
                              accentColor: amberFg,
                              label: approval.title,
                              subtitle: approval.requesterAlias.isNotEmpty
                                  ? approval.requesterAlias
                                  : approval.requesterId,
                              trailing: KubaiDuoIcon(
                                KubaiIconName.chevron,
                                size: 16,
                                color: mutedFg,
                              ),
                              onTap: () {
                                final targetRoom =
                                    approval.sourceRoomId.trim().isNotEmpty
                                    ? approval.sourceRoomId.trim()
                                    : 'direct:${approval.requesterId}';
                                Navigator.of(context).pop(
                                  _OpenRoomSheetAction(
                                    targetRoom,
                                    jumpMessageId: approval.sourceMessageId,
                                  ),
                                );
                              },
                            ),
                        ],
                      ),
                    ],
                    if (highTasks.isNotEmpty) ...[
                      const SizedBox(height: 14),
                      Text(
                        s.t('긴급 진행 업무', 'High-Priority Tasks'),
                        style: TextStyle(
                          fontSize: 12.5,
                          fontWeight: FontWeight.w700,
                          color: roseFg,
                        ),
                      ),
                      const SizedBox(height: 6),
                      KubaiMenuCard(
                        children: [
                          for (final task in highTasks.take(5))
                            KubaiMenuRow(
                              key: ValueKey('brief-jump-task-${task.id}'),
                              icon: KubaiIconName.flame,
                              accentColor: roseFg,
                              label: '#${task.id} ${task.title}',
                              subtitle: normalizeTaskStatus(task.status),
                              trailing: KubaiDuoIcon(
                                KubaiIconName.chevron,
                                size: 16,
                                color: mutedFg,
                              ),
                              onTap: () => Navigator.of(
                                context,
                              ).pop(const _OpenTabSheetAction(1)),
                            ),
                        ],
                      ),
                    ],
                    if (needsYouRooms.isNotEmpty) ...[
                      const SizedBox(height: 14),
                      Text(
                        s.t('확인이 필요한 대화방', 'Needs-You Rooms'),
                        style: TextStyle(
                          fontSize: 12.5,
                          fontWeight: FontWeight.w700,
                          color: accentFg,
                        ),
                      ),
                      const SizedBox(height: 6),
                      KubaiMenuCard(
                        children: [
                          for (final rid in needsYouRooms.take(5))
                            KubaiMenuRow(
                              key: ValueKey('brief-jump-room-$rid'),
                              icon: KubaiIconName.chat,
                              accentColor: accentFg,
                              label: c.roomTitle(rid),
                              subtitle:
                                  c.latestMessageForRoom(rid)?.text.trim() ??
                                  rid,
                              trailing: KubaiDuoIcon(
                                KubaiIconName.chevron,
                                size: 16,
                                color: mutedFg,
                              ),
                              onTap: () => Navigator.of(
                                context,
                              ).pop(_OpenRoomSheetAction(rid)),
                            ),
                        ],
                      ),
                    ],
                    if (approvals.isEmpty &&
                        highTasks.isEmpty &&
                        needsYouRooms.isEmpty) ...[
                      const SizedBox(height: 24),
                      Center(
                        child: Column(
                          children: [
                            KubaiDuoIcon(
                              KubaiIconName.check,
                              size: 32,
                              color: emeraldFg,
                              active: true,
                            ),
                            const SizedBox(height: 8),
                            Text(
                              s.t(
                                '지금 바로 처리할 긴급 항목이 없습니다.',
                                'All clear — no urgent items right now.',
                              ),
                              textAlign: TextAlign.center,
                              style: TextStyle(color: mutedFg),
                            ),
                          ],
                        ),
                      ),
                    ],
                  ],
                ),
              ),
            ],
          ),
        );
      },
    );
  }
}

class _CommandEntry {
  const _CommandEntry({
    required this.id,
    required this.title,
    required this.subtitle,
    required this.icon,
    required this.action,
    required this.keywords,
  });

  final String id;
  final String title;
  final String subtitle;
  final KubaiIconName icon;
  final _HomeSheetAction action;
  final String keywords;
}

class _CommandPaletteSheet extends StatefulWidget {
  const _CommandPaletteSheet({required this.controller});

  final HubController controller;

  @override
  State<_CommandPaletteSheet> createState() => _CommandPaletteSheetState();
}

class _CommandPaletteSheetState extends State<_CommandPaletteSheet> {
  final TextEditingController _queryCtrl = TextEditingController();
  List<String> _recentIds = const <String>[];

  @override
  void initState() {
    super.initState();
    _loadRecent();
  }

  @override
  void dispose() {
    _queryCtrl.dispose();
    super.dispose();
  }

  Future<void> _loadRecent() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final saved = prefs.getStringList(kCommandRecentPrefKey) ?? const [];
      if (!mounted) return;
      setState(() => _recentIds = saved.take(5).toList(growable: false));
    } catch (_) {}
  }

  Future<void> _recordAndExecute(_CommandEntry entry) async {
    final next = <String>[
      entry.id,
      for (final id in _recentIds)
        if (id != entry.id) id,
    ].take(5).toList(growable: false);
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setStringList(kCommandRecentPrefKey, next);
    } catch (_) {}
    if (!mounted) return;
    Navigator.of(context).pop(entry.action);
  }

  List<_CommandEntry> _buildAllCommands(AppStrings s) {
    final c = widget.controller;
    final items = <_CommandEntry>[
      _CommandEntry(
        id: 'cmd:new_task',
        title: s.t('새 업무 만들기', 'New Task'),
        subtitle: s.t('빠른 업무 등록 대화상자 열기', 'Open quick task composer'),
        icon: KubaiIconName.plus,
        action: const _OpenQuickTaskSheetAction(),
        keywords: 'new task create board 새 업무 등록',
      ),
      _CommandEntry(
        id: 'cmd:global_search',
        title: s.t('전체 검색', 'Global Search'),
        subtitle: s.t('대화방·메시지·업무·봇 검색', 'Search rooms, messages, tasks, bots'),
        icon: KubaiIconName.search,
        action: const _OpenNestedSheetAction('search'),
        keywords: 'global search find 전체 검색',
      ),
      _CommandEntry(
        id: 'cmd:activity',
        title: s.t('활동 및 알림 센터', 'Activity Center'),
        subtitle: s.t(
          '승인 대기·최근 업무·활성 방',
          'Approvals, recent tasks, active rooms',
        ),
        icon: KubaiIconName.bell,
        action: const _OpenNestedSheetAction('activity'),
        keywords: 'activity notifications alerts 활동 알림',
      ),
      _CommandEntry(
        id: 'cmd:today_brief',
        title: s.t('오늘의 브리핑', 'Today Brief'),
        subtitle: s.t('핵심 KPI 및 즉시 점프 요약', 'Live KPIs and quick jumps'),
        icon: KubaiIconName.today,
        action: const _OpenNestedSheetAction('brief'),
        keywords: 'today brief executive summary 오늘 브리핑',
      ),
      _CommandEntry(
        id: 'cmd:switch_hub',
        title: s.t('허브 빠른 전환', 'Switch Hub'),
        subtitle: s.t('저장된 허브 간 1탭 전환', '1-tap switch between saved hubs'),
        icon: KubaiIconName.hub,
        action: const _OpenNestedSheetAction('hub_switcher'),
        keywords: 'switch hub server 허브 전환',
      ),
      _CommandEntry(
        id: 'cmd:toggle_theme',
        title: s.t('화면 테마 전환 (다크/라이트)', 'Toggle Theme (Dark/Light)'),
        subtitle: c.themeMode == ThemeMode.dark
            ? s.t('현재 다크 모드 → 라이트 모드로 전환', 'Currently Dark → Switch to Light')
            : s.t('현재 라이트 모드 → 다크 모드로 전환', 'Currently Light → Switch to Dark'),
        icon: KubaiIconName.palette,
        action: const _ToggleThemeSheetAction(),
        keywords: 'toggle theme dark light mode 테마 다크 라이트',
      ),
    ];

    for (final rid in c.allRoomIds) {
      if (rid == 'history') continue;
      final title = c.roomTitle(rid);
      items.add(
        _CommandEntry(
          id: 'room:$rid',
          title: title,
          subtitle: s.t('대화방 열기 · $rid', 'Open room · $rid'),
          icon: rid.startsWith('task:')
              ? KubaiIconName.board
              : KubaiIconName.chat,
          action: _OpenRoomSheetAction(rid),
          keywords: 'room chat $rid $title 대화방',
        ),
      );
    }

    for (final bot in c.botPeers) {
      items.add(
        _CommandEntry(
          id: 'bot:${bot.id}',
          title: bot.label,
          subtitle: bot.isOnline
              ? s.t('봇 1:1 대화 · 온라인', 'Direct bot chat · Online')
              : s.t('봇 1:1 대화 · 오프라인', 'Direct bot chat · Offline'),
          icon: KubaiIconName.bot,
          action: _OpenRoomSheetAction('direct:${bot.id}'),
          keywords: 'bot peer ${bot.id} ${bot.label} ${bot.summary} 봇',
        ),
      );
    }
    return items;
  }

  @override
  Widget build(BuildContext context) {
    final c = widget.controller;
    final s = AppStrings.of(context, c);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final cs = Theme.of(context).colorScheme;
    final accentFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final mutedFg = cs.onSurface.withValues(alpha: isDark ? 0.74 : 0.70);
    final query = _queryCtrl.text.trim().toLowerCase();
    final allCommands = _buildAllCommands(s);
    final byId = <String, _CommandEntry>{for (final e in allCommands) e.id: e};

    final recentEntries = query.isEmpty
        ? _recentIds.map((id) => byId[id]).whereType<_CommandEntry>().toList()
        : const <_CommandEntry>[];
    final filtered = query.isEmpty
        ? allCommands
        : allCommands.where((e) {
            final hay = '${e.title} ${e.subtitle} ${e.keywords}'.toLowerCase();
            return hay.contains(query);
          }).toList();

    final maxHeight = MediaQuery.sizeOf(context).height * 0.84;

    return SizedBox(
      key: const ValueKey('command-palette-sheet'),
      height: maxHeight,
      child: Column(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 10, 6, 4),
            child: KubaiSheetHeader(
              title: s.t('빠른 명령 (Cmd+K)', 'Quick Actions (Cmd+K)'),
              icon: KubaiIconName.bolt,
              accentColor: accentFg,
              closeButtonKey: const ValueKey('command-palette-close-btn'),
              closeTooltip: s.t('닫기', 'Close'),
              onClose: () => Navigator.of(context).pop(),
            ),
          ),
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 2, 16, 8),
            child: TextField(
              key: const ValueKey('command-palette-input'),
              controller: _queryCtrl,
              onChanged: (_) => setState(() {}),
              decoration: InputDecoration(
                hintText: s.t('명령, 대화방, 봇 검색…', 'Search actions, rooms, bots…'),
                prefixIcon: const Padding(
                  padding: EdgeInsets.all(12),
                  child: KubaiDuoIcon(KubaiIconName.bolt, size: 18),
                ),
                isDense: true,
                contentPadding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 10,
                ),
                suffixIcon: _queryCtrl.text.isNotEmpty
                    ? IconButton(
                        style: IconButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          visualDensity: VisualDensity.standard,
                        ),
                        tooltip: s.t('지우기', 'Clear'),
                        icon: const Icon(Icons.clear_rounded, size: 18),
                        onPressed: () {
                          _queryCtrl.clear();
                          setState(() {});
                        },
                      )
                    : null,
              ),
            ),
          ),
          const Divider(height: 1),
          Expanded(
            child: filtered.isEmpty
                ? Center(
                    child: Text(
                      s.t('일치하는 명령이 없습니다.', 'No matching commands.'),
                      style: TextStyle(color: mutedFg),
                    ),
                  )
                : ListView(
                    padding: const EdgeInsets.only(bottom: 16),
                    children: [
                      if (recentEntries.isNotEmpty) ...[
                        Padding(
                          key: const ValueKey('command-recent-section'),
                          padding: const EdgeInsets.fromLTRB(16, 10, 16, 4),
                          child: Text(
                            s.t('최근 실행', 'Recent'),
                            style: TextStyle(
                              fontSize: 12,
                              fontWeight: FontWeight.w700,
                              color: accentFg,
                            ),
                          ),
                        ),
                        KubaiMenuCard(
                          margin: const EdgeInsets.symmetric(
                            horizontal: 14,
                            vertical: 4,
                          ),
                          children: [
                            for (final entry in recentEntries)
                              KubaiMenuRow(
                                key: ValueKey('command-recent-${entry.id}'),
                                icon: KubaiIconName.history,
                                accentColor: accentFg,
                                label: entry.title,
                                subtitle: entry.subtitle,
                                onTap: () => _recordAndExecute(entry),
                              ),
                          ],
                        ),
                      ],
                      Padding(
                        padding: const EdgeInsets.fromLTRB(16, 10, 16, 4),
                        child: Text(
                          s.t('명령 · 이동', 'Actions & Navigation'),
                          style: TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.w700,
                            color: mutedFg,
                          ),
                        ),
                      ),
                      KubaiMenuCard(
                        margin: const EdgeInsets.symmetric(
                          horizontal: 14,
                          vertical: 4,
                        ),
                        children: [
                          for (final entry in filtered)
                            KubaiMenuRow(
                              key: ValueKey('command-item-${entry.id}'),
                              icon: entry.icon,
                              accentColor: accentFg,
                              label: entry.title,
                              subtitle: entry.subtitle,
                              trailing: KubaiDuoIcon(
                                KubaiIconName.chevron,
                                size: 16,
                                color: mutedFg,
                              ),
                              onTap: () => _recordAndExecute(entry),
                            ),
                        ],
                      ),
                    ],
                  ),
          ),
        ],
      ),
    );
  }
}

class _QuickCreateTaskDialog extends StatefulWidget {
  const _QuickCreateTaskDialog({required this.controller});

  final HubController controller;

  @override
  State<_QuickCreateTaskDialog> createState() => _QuickCreateTaskDialogState();
}

class _QuickCreateTaskDialogState extends State<_QuickCreateTaskDialog> {
  final TextEditingController _titleCtrl = TextEditingController();
  final TextEditingController _descCtrl = TextEditingController();
  bool _saving = false;
  String? _error;

  @override
  void dispose() {
    _titleCtrl.dispose();
    _descCtrl.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final title = _titleCtrl.text.trim();
    if (title.isEmpty || _saving) return;
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      await widget.controller.createTask(
        title: title,
        description: _descCtrl.text.trim(),
      );
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _saving = false;
        _error = e.toString();
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final roseFg = isDark ? AppColors.rose : AppColors.roseLightText;
    return AlertDialog(
      key: const ValueKey('home-quick-task-dialog'),
      title: Text(
        s.t('빠른 업무 만들기', 'Quick New Task'),
        style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
      ),
      content: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            TextField(
              key: const ValueKey('home-quick-task-title'),
              controller: _titleCtrl,
              onChanged: (_) => setState(() {}),
              decoration: InputDecoration(
                labelText: s.t('업무 제목', 'Task title'),
              ),
            ),
            const SizedBox(height: 10),
            TextField(
              key: const ValueKey('home-quick-task-desc'),
              controller: _descCtrl,
              maxLines: 3,
              minLines: 2,
              decoration: InputDecoration(
                labelText: s.t('설명 (선택)', 'Description (optional)'),
              ),
            ),
            if (_error != null) ...[
              const SizedBox(height: 8),
              Text(_error!, style: TextStyle(fontSize: 12, color: roseFg)),
            ],
          ],
        ),
      ),
      actions: [
        TextButton(
          style: TextButton.styleFrom(
            minimumSize: const Size(48, 48),
            visualDensity: VisualDensity.standard,
            tapTargetSize: MaterialTapTargetSize.padded,
          ),
          onPressed: _saving ? null : () => Navigator.of(context).pop(false),
          child: Text(s.t('취소', 'Cancel')),
        ),
        FilledButton(
          key: const ValueKey('home-quick-task-submit'),
          style: FilledButton.styleFrom(
            minimumSize: const Size(48, 48),
            visualDensity: VisualDensity.standard,
            tapTargetSize: MaterialTapTargetSize.padded,
          ),
          onPressed: _saving || _titleCtrl.text.trim().isEmpty ? null : _submit,
          child: Text(s.t('등록', 'Create')),
        ),
      ],
    );
  }
}

class _HomeMoreSheet extends StatelessWidget {
  const _HomeMoreSheet({required this.controller});

  final HubController controller;

  /// One cute/clean soft-rounded menu tile with a pastel-tinted icon badge
  /// and optional live count badge. Tiles keep the exact keys, semantics, and
  /// pop-with-action behavior of the former menu rows while giving the More
  /// sheet its playful 2×2 grid (every tile is a `>= 48dp` tap target).
  Widget _buildMoreTile({
    required BuildContext context,
    required AppStrings s,
    required bool isDark,
    required Key tileKey,
    required Color accent,
    required Widget icon,
    int? badgeCount,
    required String label,
    required String subtitle,
    required String semanticLabel,
    required _HomeSheetAction action,
  }) {
    final tileBg = isDark ? AppColors.darkCard : AppColors.lightCard;
    final tileBorder = isDark
        ? AppColors.darkBorderSubtle
        : AppColors.lightBorder;
    final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    Widget badgeChild = icon;
    if (badgeCount != null) {
      badgeChild = Badge(
        isLabelVisible: badgeCount > 0,
        backgroundColor: isDark
            ? AppColors.unreadBadgeDarkBg
            : AppColors.roseLightText,
        textColor: AppColors.unreadBadgeDarkFg,
        label: Text('$badgeCount'),
        child: icon,
      );
    }
    return Semantics(
      button: true,
      label: semanticLabel,
      child: Material(
        color: tileBg,
        borderRadius: BorderRadius.circular(AppRadius.card),
        child: InkWell(
          key: tileKey,
          borderRadius: BorderRadius.circular(AppRadius.card),
          onTap: () => Navigator.of(context).pop(action),
          child: Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(AppRadius.card),
              border: Border.all(color: tileBorder, width: 0.9),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Container(
                  width: 38,
                  height: 38,
                  decoration: BoxDecoration(
                    color: accent.withValues(alpha: isDark ? 0.16 : 0.12),
                    borderRadius: BorderRadius.circular(AppRadius.sm),
                    border: Border.all(
                      color: accent.withValues(alpha: isDark ? 0.30 : 0.22),
                      width: 0.8,
                    ),
                  ),
                  child: Center(child: badgeChild),
                ),
                const SizedBox(height: 10),
                Text(
                  label,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w700,
                    letterSpacing: -0.2,
                    height: 1.3,
                  ),
                ),
                const SizedBox(height: 2),
                Text(
                  subtitle,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 10.5,
                    height: 1.35,
                    color: muted,
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: controller,
      builder: (context, _) {
        final s = AppStrings.of(context, controller);
        final isDark = Theme.of(context).brightness == Brightness.dark;
        final accent = isDark ? AppColors.teal : AppColors.chatUnreadLight;
        final activityCount =
            controller.pendingApprovals.length +
            controller.totalUnreadCount +
            controller.reviewTaskCount;
        final inboxCount = controller.inboxActionCount;

        return AppSheetSafeArea(
          key: const ValueKey('home-more-sheet'),
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 16),
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                KubaiSheetHeader(
                  title: s.t('더보기', 'More'),
                  icon: KubaiIconName.more,
                  accentColor: accent,
                  closeButtonKey: const ValueKey('home-more-close-btn'),
                  closeTooltip: s.t('닫기', 'Close'),
                  onClose: () => Navigator.of(context).pop(),
                ),
                const SizedBox(height: 8),
                IntrinsicHeight(
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Expanded(
                        child: _buildMoreTile(
                          context: context,
                          s: s,
                          isDark: isDark,
                          tileKey: const Key('home-more-ceo-inbox-btn'),
                          accent: accent,
                          icon: Icon(
                            Icons.inbox_rounded,
                            size: 19,
                            color: accent,
                          ),
                          badgeCount: inboxCount,
                          label: s.t('확인할 일 (CEO 인박스)', 'Decision Inbox'),
                          subtitle: s.t(
                            '승인 요청·막힘 해제·답변 필요 항목 확인',
                            'Review approvals, blockers & pending replies',
                          ),
                          semanticLabel: s.t(
                            '확인할 일 (CEO 인박스)',
                            'Decision Inbox',
                          ),
                          action: const _OpenNestedSheetAction('ceo_inbox'),
                        ),
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: _buildMoreTile(
                          context: context,
                          s: s,
                          isDark: isDark,
                          tileKey: const ValueKey('home-today-brief-btn'),
                          accent: isDark
                              ? AppColors.amber
                              : AppColors.amberLightText,
                          icon: KubaiDuoIcon(
                            KubaiIconName.today,
                            size: 19,
                            color: isDark
                                ? AppColors.amber
                                : AppColors.amberLightText,
                          ),
                          label: s.t('오늘의 브리핑', 'Today Brief'),
                          subtitle: s.t(
                            '핵심 지표·승인 대기·주요 업무 요약',
                            'Daily KPIs, pending approvals & key tasks',
                          ),
                          semanticLabel: s.t('오늘의 브리핑', 'Today brief'),
                          action: const _OpenNestedSheetAction('brief'),
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 10),
                IntrinsicHeight(
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Expanded(
                        child: _buildMoreTile(
                          context: context,
                          s: s,
                          isDark: isDark,
                          tileKey: const ValueKey('home-command-sheet-btn'),
                          accent: isDark
                              ? AppColors.violet
                              : AppColors.violetLightText,
                          icon: KubaiDuoIcon(
                            KubaiIconName.bolt,
                            size: 19,
                            color: isDark
                                ? AppColors.violet
                                : AppColors.violetLightText,
                          ),
                          label: s.t('빠른 명령', 'Quick Commands'),
                          subtitle: s.t(
                            '검색·탭 이동·테마 전환 빠르게 실행',
                            'Jump tabs, search, or toggle theme',
                          ),
                          semanticLabel: s.t(
                            '빠른 명령 팔레트',
                            'Quick command palette',
                          ),
                          action: const _OpenNestedSheetAction('command'),
                        ),
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: _buildMoreTile(
                          context: context,
                          s: s,
                          isDark: isDark,
                          tileKey: const Key('home-activity-btn'),
                          accent: isDark
                              ? AppColors.cyan
                              : AppColors.cyanLightText,
                          icon: KubaiDuoIcon(
                            KubaiIconName.bell,
                            size: 19,
                            color: isDark
                                ? AppColors.cyan
                                : AppColors.cyanLightText,
                          ),
                          badgeCount: activityCount,
                          label: s.t('활동 센터', 'Activity Center'),
                          subtitle: s.t(
                            '승인·미확인 대화·검토 업무 한눈에 확인',
                            'Approvals, unread chats & tasks in review',
                          ),
                          semanticLabel: s.t(
                            '활동 및 알림 센터',
                            'Activity and notifications center',
                          ),
                          action: const _OpenNestedSheetAction('activity'),
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 10),
                KubaiMenuCard(
                  children: [
                    SwitchListTile(
                      key: const Key('home-ui-mode-toggle'),
                      secondary: Container(
                        width: 30,
                        height: 30,
                        decoration: BoxDecoration(
                          color: accent.withValues(alpha: isDark ? 0.15 : 0.11),
                          borderRadius: BorderRadius.circular(AppRadius.sm),
                          border: Border.all(
                            color: accent.withValues(
                              alpha: isDark ? 0.30 : 0.22,
                            ),
                            width: 0.8,
                          ),
                        ),
                        child: Center(
                          child: KubaiDuoIcon(
                            KubaiIconName.tune,
                            size: 17,
                            color: accent,
                          ),
                        ),
                      ),
                      title: Text(
                        s.t('고급 도구 표시', 'Show Advanced Tools'),
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 13.5,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      subtitle: Text(
                        s.t(
                          '항상 상단바에 CEO 인박스 및 고급 제어 표시',
                          'Always show CEO Inbox & power controls in top bar',
                        ),
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(fontSize: 12),
                      ),
                      value: controller.isAdvancedMode,
                      onChanged: (v) => controller.setUiMode(
                        v ? HubUiMode.advanced : HubUiMode.simple,
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}
