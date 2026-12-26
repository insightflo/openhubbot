part of '../hub_controller.dart';

/// Foreground/background alert parity, native lastSeenMsgId sync, and live
/// background service status plumbing for [HubController].
extension HubControllerAlertsExt on HubController {
  /// Effective `notify_mode` (`all`/`focus`/`decisions`/`off`) for [peerId].
  /// Falls back to `notify_muted` when `notify_mode` is absent on older hubs.
  String effectiveNotifyModeForPeer(String peerId) {
    final trimmed = peerId.trim();
    if (trimmed.isEmpty) return 'all';
    final peer = peerById(trimmed);
    if (peer != null) {
      return resolveEffectiveNotifyMode(
        notifyMode: peer.notifyMode,
        notifyMuted: peer.notifyMuted,
      );
    }
    if (trimmed == 'hubbot') {
      return resolveEffectiveNotifyMode(
        notifyMode: _hubBotNotifyMode,
        notifyMuted: _hubBotNotifyMuted,
      );
    }
    return 'all';
  }

  /// Queries live status from Android's `HubAlertService` and updates listeners
  /// if it changed. Safely no-ops on non-Android or missing plugins.
  Future<BackgroundAlertStatus?> refreshBackgroundAlertStatus() async {
    final status = await _backgroundAlertService.getStatus();
    if (_disposed || status == null) return status;
    _applyBackgroundAlertStatus(status);
    return status;
  }

  bool _matchesActiveHubUrl(String? rawUrl) {
    final candidate = normalizeHubUrl(rawUrl ?? '');
    final active = normalizeHubUrl(activeHub?.url ?? '');
    if (candidate.isEmpty || active.isEmpty) return false;
    return candidate.toLowerCase() == active.toLowerCase();
  }

  void _applyBackgroundAlertStatus(BackgroundAlertStatus next) {
    if (_backgroundAlertStatus == next) return;
    _backgroundAlertStatus = next;
    if (next.state != BackgroundAlertState.stopped &&
        next.lastSeenMsgId > 0 &&
        _matchesActiveHubUrl(next.hubUrl) &&
        next.lastSeenMsgId > _highestNotifiedMsgId) {
      _highestNotifiedMsgId = next.lastSeenMsgId;
      if (next.lastSeenMsgId > _alertBaselineMsgId) {
        _alertBaselineMsgId = next.lastSeenMsgId;
      }
    }
    if (!_disposed) _notify();
  }

  Future<void> _syncLastSeenFromNative() async {
    if (!_backgroundAlertsEnabled) return;
    final nativeId = await _backgroundAlertService.getLastSeenMsgId();
    if (_disposed || nativeId <= 0) return;
    if (nativeId > _highestNotifiedMsgId) {
      _highestNotifiedMsgId = nativeId;
    }
    if (nativeId > _alertBaselineMsgId) {
      _alertBaselineMsgId = nativeId;
    }
  }

  void _advanceHighestNotifiedMsgId(int msgId, {bool recordFcmSeen = true}) {
    if (msgId <= 0) return;
    if (recordFcmSeen && fcmActiveForActiveHub) {
      unawaited(
        _fcmPushService.recordSeenMessageId(msgId, hubId: activeHub?.id),
      );
    }
    if (msgId > _highestNotifiedMsgId) {
      _highestNotifiedMsgId = msgId;
      if (_backgroundAlertsEnabled) {
        unawaited(_backgroundAlertService.setLastSeenMsgId(msgId));
      }
      if (recordFcmSeen && fcmActiveForActiveHub) {
        unawaited(
          _fcmPushService.recordLastSeenMessageId(
            msgId,
            hubId: activeHub?.id,
          ),
        );
      }
    }
  }

  void _resetAlertTrackingState({required bool resetWatermark}) {
    _hubSupportsAlertEvents = false;
    _alertMessageIds.clear();
    _rungAlertMessageIds.clear();
    _alertBaselineMsgId = 0;
    if (resetWatermark) {
      _highestNotifiedMsgId = 0;
    }
  }

  ChatMessage? _findCachedMessageById(int messageId) {
    for (final list in _roomMessages.values) {
      for (final msg in list) {
        if (msg.id == messageId) return msg;
      }
    }
    return null;
  }

  bool _isUrgentAlertTypeOrText({String? type, String? text}) {
    if (type != null && fcmBypassesQuietHours(type)) return true;
    final clean = text ?? '';
    if (clean.isEmpty) return false;
    return isDecisionLikeText(clean) || clean.contains('[결정필요]');
  }

  bool _canEmitAlertNow({bool urgent = false}) =>
      _notificationsEnabled &&
      enableNotifications &&
      (urgent || !isWithinQuietHours());

  bool _isMessageAlreadyReadOrOpen(int msgId, String roomId) {
    if (_currentlyOpenRoomId == roomId) return true;
    final readWatermark = _readWatermarks[roomId] ?? 0;
    return readWatermark > 0 && msgId <= readWatermark;
  }

  bool _isReplyToHumanMessage(ChatMessage msg) {
    final replyToId = msg.replyToId;
    if (replyToId == null || replyToId <= 0) return false;
    final replyFrom = msg.replyToFromId?.trim() ?? '';
    if (replyFrom.isNotEmpty) return isMySender(replyFrom);
    final original = _findCachedMessageById(replyToId);
    if (original != null) return isMySender(original.fromId);
    return false;
  }

  bool _shouldLegacyNotifyWithMode(ChatMessage msg, {required String roomId}) {
    if (!shouldNotifyForMessage(msg, roomId: roomId)) return false;
    final mode = effectiveNotifyModeForPeer(msg.fromId);
    return shouldLegacyNotifyForMessage(
      mode: mode,
      text: msg.text,
      fromKind: msg.fromKind,
      replyToHuman: _isReplyToHumanMessage(msg),
    );
  }

  void _dispatchMessageNotification(ChatMessage msg, {required String roomId}) {
    final body = msg.text.trim().isNotEmpty
        ? msg.text.trim()
        : (msg.attachments.isNotEmpty
              ? strings.t(
                  '📎 첨부파일 ${msg.attachments.length}개',
                  '📎 ${msg.attachments.length} attachment(s)',
                )
              : strings.t('새 메시지', 'New message'));
    final dispatch = _alertDispatcher ?? NotificationService.instance.showAlert;
    dispatch(
      id: 4200 + (msg.id % 50000),
      title: senderLabelFor(msg),
      body: body,
      payload: roomId,
    );
  }

  void _handleAlertSseEvent(Map<String, dynamic> payload) {
    final rawId = payload['message_id'] ?? payload['id'];
    final messageId = rawId is num
        ? rawId.toInt()
        : int.tryParse(rawId?.toString().trim() ?? '');
    if (messageId == null || messageId <= 0) return;

    _hubSupportsAlertEvents = true;
    addBoundedId(_alertMessageIds, messageId);

    if (_rungAlertMessageIds.contains(messageId)) return;
    if (_alertBaselineMsgId > 0 && messageId <= _alertBaselineMsgId) {
      addBoundedId(_rungAlertMessageIds, messageId);
      return;
    }

    final rawRoom = payload['room_id']?.toString().trim() ?? '';
    final cached = _findCachedMessageById(messageId);
    final roomId = rawRoom.isNotEmpty
        ? HubController.normalizeRoomId(rawRoom)
        : (cached != null ? _classifyRoomForMessage(cached) : '');

    if (roomId.startsWith('peer:')) {
      addBoundedId(_rungAlertMessageIds, messageId);
      return;
    }

    final payloadAlertType =
        (payload['type'] ?? payload['alert_kind'] ?? payload['kind'])
            ?.toString();
    if (cached != null) {
      final resolvedRoom = roomId.isNotEmpty
          ? roomId
          : _classifyRoomForMessage(cached);
      final urgent = _isUrgentAlertTypeOrText(
        type: payloadAlertType,
        text: cached.text,
      );
      final suppressedByQuietHours = isWithinQuietHours() && !urgent;
      if (!suppressedByQuietHours) {
        addBoundedId(_rungAlertMessageIds, messageId);
      }
      _advanceHighestNotifiedMsgId(
        messageId,
        recordFcmSeen: !suppressedByQuietHours,
      );
      if (_canEmitAlertNow(urgent: urgent) &&
          !_isMessageAlreadyReadOrOpen(messageId, resolvedRoom)) {
        _dispatchMessageNotification(cached, roomId: resolvedRoom);
      }
      return;
    }

    // If the alert frame carries an explicit body/text directly, notify now;
    // otherwise keep messageId in `_alertMessageIds` so the matching `message`
    // frame rings once with full sender + body text.
    final explicitBody = (payload['body'] ?? payload['text'])?.toString().trim() ?? '';
    if (explicitBody.isNotEmpty) {
      final urgent = _isUrgentAlertTypeOrText(
        type: payloadAlertType,
        text: explicitBody,
      );
      final suppressedByQuietHours = isWithinQuietHours() && !urgent;
      if (!suppressedByQuietHours) {
        addBoundedId(_rungAlertMessageIds, messageId);
      }
      _advanceHighestNotifiedMsgId(
        messageId,
        recordFcmSeen: !suppressedByQuietHours,
      );
      if (_canEmitAlertNow(urgent: urgent) &&
          (roomId.isEmpty || !_isMessageAlreadyReadOrOpen(messageId, roomId))) {
        final fromId = payload['from_id']?.toString().trim() ?? '';
        final peer = fromId.isNotEmpty ? peerById(fromId) : null;
        final title = (payload['title'] ??
                payload['from_display_name'] ??
                payload['from_alias'])
            ?.toString()
            .trim();
        final resolvedTitle = (title != null && title.isNotEmpty)
            ? title
            : (peer?.label ?? (fromId.isNotEmpty ? fromId : 'OpenHubBot'));
        final dispatch =
            _alertDispatcher ?? NotificationService.instance.showAlert;
        dispatch(
          id: 4200 + (messageId % 50000),
          title: resolvedTitle,
          body: explicitBody,
          payload: roomId.isNotEmpty ? roomId : 'all',
        );
      }
    }
  }

  void _processIngestedNotifications(List<(ChatMessage, String)> entries) {
    if (entries.isEmpty) return;
    final candidates = <(ChatMessage, String)>[];
    if (_hubSupportsAlertEvents) {
      for (final entry in entries) {
        final msg = entry.$1;
        final roomId = entry.$2;
        if (!_alertMessageIds.contains(msg.id)) continue;
        if (_rungAlertMessageIds.contains(msg.id)) continue;
        if (_alertBaselineMsgId > 0 && msg.id <= _alertBaselineMsgId) {
          addBoundedId(_rungAlertMessageIds, msg.id);
          continue;
        }
        final urgent = _isUrgentAlertTypeOrText(text: msg.text);
        final suppressedByQuietHours = isWithinQuietHours() && !urgent;
        if (!suppressedByQuietHours) {
          addBoundedId(_rungAlertMessageIds, msg.id);
        }
        _advanceHighestNotifiedMsgId(
          msg.id,
          recordFcmSeen: !suppressedByQuietHours,
        );
        if (_canEmitAlertNow(urgent: urgent) &&
            !_isMessageAlreadyReadOrOpen(msg.id, roomId)) {
          candidates.add(entry);
        }
      }
    } else {
      for (final entry in entries) {
        final msg = entry.$1;
        final roomId = entry.$2;
        if (msg.id <= _highestNotifiedMsgId) continue;
        final urgent = _isUrgentAlertTypeOrText(text: msg.text);
        final suppressedByQuietHours = isWithinQuietHours() && !urgent;
        _advanceHighestNotifiedMsgId(
          msg.id,
          recordFcmSeen: !suppressedByQuietHours,
        );
        if (_shouldLegacyNotifyWithMode(msg, roomId: roomId) &&
            _canEmitAlertNow(urgent: urgent) &&
            !_isMessageAlreadyReadOrOpen(msg.id, roomId)) {
          candidates.add(entry);
        }
      }
    }
    if (candidates.isEmpty) return;
    final start = candidates.length > kMaxResumeBurstAlerts
        ? candidates.length - kMaxResumeBurstAlerts
        : 0;
    for (var i = start; i < candidates.length; i++) {
      _dispatchMessageNotification(candidates[i].$1, roomId: candidates[i].$2);
    }
  }

  String? _computeDesiredBackgroundSyncKey() {
    final hub = activeHub;
    if (!shouldStartBackgroundSseService(
      backgroundAlertsEnabled: _backgroundAlertsEnabled,
      hasActiveHub: hub != null,
      isDemoHub: hub != null && isDemoHub(hub),
      fcmActiveForActiveHub: fcmActiveForActiveHub,
    )) {
      return null;
    }
    final cookie = hub!.extraHeaders['Cookie'] ?? '';
    final userAgent = hub.extraHeaders['User-Agent'] ?? '';
    return '${hub.id}|${hub.url}|${hub.token}|${hub.cfAccessClientId}|${hub.cfAccessClientSecret}|$cookie|$userAgent';
  }

  Future<void> _syncBackgroundAlertsImpl() async {
    final hub = activeHub;
    final desiredKey = _computeDesiredBackgroundSyncKey();
    if (desiredKey == _backgroundSyncKey) {
      if (desiredKey == null) return;
      final running = await _backgroundAlertService.isRunning();
      if (_disposed || running) return;
      if (_computeDesiredBackgroundSyncKey() != desiredKey) return;
      _backgroundSyncKey = null;
      final latestHub = activeHub;
      if (latestHub == null) return;
      final restarted = await _backgroundAlertService.start(
        url: latestHub.url,
        token: latestHub.token,
        hubName: latestHub.name,
        myPeerId: mePeer?.id,
        cfClientId: latestHub.cfAccessClientId,
        cfClientSecret: latestHub.cfAccessClientSecret,
        cookie: latestHub.extraHeaders['Cookie'] ?? '',
        userAgent: latestHub.extraHeaders['User-Agent'] ?? '',
      );
      if (restarted) {
        _backgroundSyncKey = desiredKey;
        _applyBackgroundAlertStatus(
          BackgroundAlertStatus(
            state: BackgroundAlertState.connecting,
            isRunning: true,
            hubName: latestHub.name,
          ),
        );
      }
      return;
    }

    final hadSyncedHub = _backgroundSyncKey != null;
    _backgroundSyncKey = null;
    if (hadSyncedHub || desiredKey == null) {
      await _backgroundAlertService.stop();
      _applyBackgroundAlertStatus(const BackgroundAlertStatus.stopped());
    }
    if (desiredKey == null || hub == null) return;

    final started = await _backgroundAlertService.start(
      url: hub.url,
      token: hub.token,
      hubName: hub.name,
      myPeerId: mePeer?.id,
      cfClientId: hub.cfAccessClientId,
      cfClientSecret: hub.cfAccessClientSecret,
      cookie: hub.extraHeaders['Cookie'] ?? '',
      userAgent: hub.extraHeaders['User-Agent'] ?? '',
    );
    if (started) {
      _backgroundSyncKey = desiredKey;
      _applyBackgroundAlertStatus(
        BackgroundAlertStatus(
          state: BackgroundAlertState.connecting,
          isRunning: true,
          hubName: hub.name,
        ),
      );
    }
  }

  Future<void> _syncLastSeenFromFcm() async {
    final fcmId = await _fcmPushService.getLastSeenMessageId(
      hubId: activeHub?.id,
    );
    if (_disposed || fcmId <= 0) return;
    if (fcmId > _highestNotifiedMsgId) {
      _highestNotifiedMsgId = fcmId;
    }
    if (fcmId > _alertBaselineMsgId) {
      _alertBaselineMsgId = fcmId;
    }
  }

  void _attachFcmListeners() {
    _fcmPushService.setActiveClientProvider(
      (hubId) => _disposed || activeHub?.id != hubId ? null : _client,
    );
    _fcmForegroundSub = _fcmPushService.onForegroundPayload.listen(
      _handleFcmForegroundPayload,
    );
    _fcmRegLostSub = _fcmPushService.onRegistrationLost.listen(
      _handleFcmRegistrationLost,
    );
  }

  void _onDisconnectFcmCleanup() {
    _fcmPushService.clearActiveClient();
    final hubForFcmRevoke = activeHub;
    if (hubForFcmRevoke != null &&
        !isDemoHub(hubForFcmRevoke) &&
        (_fcmActiveHubId == hubForFcmRevoke.id ||
            _fcmPushService.isRegisteredForHub(hubForFcmRevoke.id))) {
      _fcmActiveHubId = null;
      unawaited(_revokeFcmRegistrationForHub(hubForFcmRevoke));
    } else {
      _fcmActiveHubId = null;
    }
    _pushCapabilities = null;
  }

  void _handleFcmRegistrationLost(String lostHubId) {
    if (_disposed) return;
    if (activeHub?.id != lostHubId) return;
    if (_fcmActiveHubId != lostHubId) return;
    _fcmActiveHubId = null;
    unawaited(_syncBackgroundAlerts());
    _notify();
  }

  Future<void> _syncFcmRegistration(int epoch, {bool isResume = false}) async {
    final hub = activeHub;
    final client = _client;
    if (hub == null ||
        client == null ||
        isDemoHub(hub) ||
        !enableNotifications) {
      return;
    }
    if (!_notificationsEnabled) {
      await _revokeFcmForActiveHub();
      return;
    }

    final capabilities = await client.fetchPushCapabilities();
    if (_disposed || epoch != _connectionEpoch) return;
    _pushCapabilities = capabilities;

    if (capabilities == null) {
      if (isResume) return;
      _notify();
      return;
    }

    if (!capabilities.fcmEnabled) {
      final wasActive = _fcmActiveHubId == hub.id;
      if (wasActive) {
        _fcmActiveHubId = null;
        await _fcmPushService.clearLocalRegistrationForHub(hub.id);
        await _syncBackgroundAlerts();
      }
      _notify();
      return;
    }

    // On resume, if server still lists active FCM devices and this hub is
    // registered locally, skip redundant POST registration.
    if (isResume &&
        _fcmActiveHubId == hub.id &&
        capabilities.fcmActiveDevices > 0) {
      _notify();
      return;
    }

    final registered = await _fcmPushService.syncRegistrationForHub(
      client: client,
      hubId: hub.id,
      appVersion: appVersion,
      notificationsEnabled: _notificationsEnabled,
      preloadedCapabilities: capabilities,
    );
    if (_disposed || epoch != _connectionEpoch) return;

    if (registered) {
      _fcmActiveHubId = hub.id;
      if (_highestNotifiedMsgId > 0) {
        unawaited(
          _fcmPushService.recordLastSeenMessageId(
            _highestNotifiedMsgId,
            hubId: hub.id,
          ),
        );
      }
      // FCM is live for this hub: ensure the always-on foreground service stops.
      await _syncBackgroundAlerts();
      _notify();
    } else if (_fcmActiveHubId == hub.id) {
      _fcmActiveHubId = null;
      await _fcmPushService.clearLocalRegistrationForHub(hub.id);
      await _syncBackgroundAlerts();
      _notify();
    } else {
      _notify();
    }
  }

  Future<void> _revokeFcmForActiveHub() async {
    final hub = activeHub;
    final hadActive = _fcmActiveHubId != null;
    _fcmActiveHubId = null;
    if (hub != null && !isDemoHub(hub)) {
      await _revokeFcmRegistrationForHub(hub);
    }
    if (hadActive && !_disposed) {
      await _syncBackgroundAlerts();
      _notify();
    }
  }

  Future<void> _revokeFcmRegistrationForHub(HubProfile hub) async {
    final tempClient = _createClient(hub);
    try {
      await _fcmPushService.revokeRegistration(
        client: tempClient,
        hubId: hub.id,
      );
    } finally {
      tempClient.close();
    }
  }

  void _handleFcmForegroundPayload(FcmAlertPayload payload) {
    if (_disposed) return;
    unawaited(
      _fcmPushService.handleForegroundPayload(
        payload,
        notificationsEnabled: _notificationsEnabled && enableNotifications,
        isQuietHours: isWithinQuietHours(),
        highestNotifiedMsgId: _highestNotifiedMsgId,
        hubId: activeHub?.id,
        currentlyOpenRoomId: _currentlyOpenRoomId,
        hasAlreadyRung: (id) => _rungAlertMessageIds.contains(id),
        onAdvanceMsgId: (id) {
          addBoundedId(_rungAlertMessageIds, id);
          _advanceHighestNotifiedMsgId(id);
        },
      ),
    );
  }

  void _onResumeAlertSync() {
    unawaited(_syncLastSeenFromFcm());
    if (enableNotifications && _notificationsEnabled && activeHub != null) {
      unawaited(_syncFcmRegistration(_connectionEpoch, isResume: true));
    }
    if (!_backgroundAlertsEnabled) return;
    unawaited(_syncLastSeenFromNative());
    unawaited(_syncBackgroundAlerts());
    unawaited(refreshBackgroundAlertStatus());
  }

  void _hydrateSnapshotAlerts(HubSnapshot snap) {
    final hubBotIdx = _peers.indexWhere((p) => p.id == 'hubbot');
    if (hubBotIdx >= 0) {
      _hubBotNotifyMuted = _peers[hubBotIdx].notifyMuted;
      _hubBotNotifyMode = _peers[hubBotIdx].notifyMode ?? _hubBotNotifyMode;
    } else if (snap.hubbot?.notifyMode != null) {
      _hubBotNotifyMode = snap.hubbot!.notifyMode;
      _hubBotNotifyMuted = snap.hubbot!.notifyMode == 'off';
    }
    final snapAlertIds = snap.alertMessageIds;
    if (snapAlertIds != null) {
      _hubSupportsAlertEvents = true;
      for (final id in snapAlertIds) {
        addBoundedId(_alertMessageIds, id);
      }
    }
  }

  void _processSnapshotNotifications(HubSnapshot snap) {
    if (!_hasSeededNotifBaseline) {
      for (final m in snap.recentMessages) {
        if (m.id > _highestNotifiedMsgId) _highestNotifiedMsgId = m.id;
      }
      if (_highestNotifiedMsgId > _alertBaselineMsgId) {
        _alertBaselineMsgId = _highestNotifiedMsgId;
      }
      final snapAlertIds = snap.alertMessageIds;
      if (snapAlertIds != null) {
        for (final id in snapAlertIds) {
          addBoundedId(_rungAlertMessageIds, id);
        }
      }
      for (final t in snap.tasks) {
        if (t.status == 'review') _notifiedReviewTaskIds.add(t.id);
      }
      _ingestMessages(snap.recentMessages, notifyOnNew: false);
      _hasSeededNotifBaseline = true;
      return;
    }
    _ingestMessages(snap.recentMessages, notifyOnNew: true);
    for (final t in snap.tasks) {
      if (t.status == 'review' && !_notifiedReviewTaskIds.contains(t.id)) {
        _notifiedReviewTaskIds.add(t.id);
        final canReviewAlert =
            t.assignees.isEmpty ||
            t.assignees.any((id) {
              final m = effectiveNotifyModeForPeer(id);
              return m == 'all' || m == 'focus';
            });
        if (canReviewAlert && _canEmitAlertNow()) {
          (_alertDispatcher ?? NotificationService.instance.showAlert)(
            title: strings.t(
              '📋 확인 필요 · #${t.id}',
              '📋 Review Needed · #${t.id}',
            ),
            body: t.title,
            payload: '/board',
          );
        }
      }
    }
  }
}
