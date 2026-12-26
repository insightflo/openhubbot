part of '../chat_room_screen.dart';

/// Attachment picking/preview/opening, `_send` with the optimistic
/// queue/retry/error flow, approval cards and quick choices, message
/// formatters, and `@mention` / `/slash` composer autocomplete for
/// `_ChatRoomScreenState`.
extension _ChatRoomAttachmentsAndSend on _ChatRoomScreenState {
  Future<List<PendingAttachment>> _defaultPickAttachments() async {
    final result = await FilePicker.platform.pickFiles(
      type: FileType.any,
      allowMultiple: true,
      withData: true,
    );
    if (result == null) return const [];
    return [
      for (final file in result.files)
        if (file.bytes != null && file.bytes!.isNotEmpty)
          PendingAttachment(name: file.name, bytes: file.bytes!),
    ];
  }

  Future<void> _addAttachments() async {
    if (_sending) return;
    final s = AppStrings.of(context, widget.controller);
    if (_pendingAttachments.length >= _maxAttachments) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            s.t(
              '첨부파일은 최대 5개까지 선택할 수 있습니다.',
              'You can select up to 5 attachments.',
            ),
          ),
        ),
      );
      return;
    }

    List<PendingAttachment> picked;
    try {
      picked = await (widget.attachmentPicker ?? _defaultPickAttachments)();
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(s.t('파일을 열 수 없습니다: $e', 'Could not open file: $e')),
        ),
      );
      return;
    }
    if (!mounted) return;

    final usable = picked.where((item) => item.bytes.isNotEmpty).toList();
    if (usable.isEmpty) return;
    final remaining = _maxAttachments - _pendingAttachments.length;
    final accepted = usable.take(remaining).toList();
    _mutate(() => _pendingAttachments.addAll(accepted));
    if (usable.length > accepted.length) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            s.t(
              '첨부파일은 최대 5개까지 선택할 수 있습니다.',
              'You can select up to 5 attachments.',
            ),
          ),
        ),
      );
    }
  }

  MediaViewerService get _mediaViewer =>
      widget.mediaViewerService ?? MediaViewerService.instance;

  bool _isTextPreviewableFile(String filename, String mime) {
    final cleanMime = mime.split(';').first.trim().toLowerCase();
    if (cleanMime.startsWith('text/') && cleanMime != 'text/html') {
      return true;
    }
    if (cleanMime == 'application/json' ||
        cleanMime == 'application/xml' ||
        cleanMime == 'application/javascript' ||
        cleanMime == 'application/x-yaml') {
      return true;
    }
    final dot = filename.lastIndexOf('.');
    if (dot >= 0 && dot + 1 < filename.length) {
      final ext = filename.substring(dot + 1).trim().toLowerCase();
      if (_textPreviewExtensions.contains(ext)) return true;
    }
    return false;
  }

  Future<void> _showDownloadedTextSheet({
    required String filename,
    required String uri,
    required String mimeType,
    required String text,
    required bool truncated,
  }) async {
    if (!mounted) return;
    final s = AppStrings.of(context, widget.controller);
    var copied = false;
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (ctx) {
        final theme = Theme.of(ctx);
        final maxH = MediaQuery.of(ctx).size.height * 0.82;
        return StatefulBuilder(
          builder: (ctx, setSheetState) {
            return SizedBox(
              height: maxH,
              child: AppSheetSafeArea(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Padding(
                      padding: const EdgeInsets.fromLTRB(16, 12, 8, 8),
                    child: Row(
                      children: [
                        const Icon(Icons.description_outlined, size: 20),
                        const SizedBox(width: 8),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                filename,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(
                                  fontWeight: FontWeight.w600,
                                  fontSize: 14,
                                ),
                              ),
                              Text(
                                s.t('Downloads에 저장됨', 'Saved to Downloads'),
                                style: TextStyle(
                                  fontSize: 11,
                                  color: theme.colorScheme.onSurfaceVariant,
                                ),
                              ),
                            ],
                          ),
                        ),
                        TextButton.icon(
                          onPressed: () async {
                            await Clipboard.setData(ClipboardData(text: text));
                            setSheetState(() => copied = true);
                          },
                          icon: Icon(
                            copied ? Icons.check : Icons.copy,
                            size: 16,
                          ),
                          label: Text(
                            copied ? s.t('복사됨', 'Copied') : s.t('복사', 'Copy'),
                          ),
                        ),
                        IconButton(
                          tooltip: s.t('외부 앱으로 열기', 'Open in external app'),
                          icon: const Icon(Icons.open_in_new, size: 19),
                          onPressed: () async {
                            final opened = await _mediaViewer
                                .openDownloadedFile(
                                  uri: uri,
                                  mimeType: mimeType,
                                  filename: filename,
                                );
                            if (!opened && ctx.mounted) {
                              ScaffoldMessenger.of(ctx).showSnackBar(
                                SnackBar(
                                  content: Text(
                                    s.t(
                                      '이 파일을 열 수 있는 외부 앱이 없습니다.',
                                      'No external app available to open this file.',
                                    ),
                                  ),
                                ),
                              );
                            }
                          },
                        ),
                        IconButton(
                          tooltip: s.t('닫기', 'Close'),
                          icon: const Icon(Icons.close, size: 20),
                          onPressed: () => Navigator.of(ctx).pop(),
                        ),
                      ],
                    ),
                  ),
                  const Divider(height: 1),
                  if (truncated)
                    Container(
                      color: theme.colorScheme.secondaryContainer.withValues(
                        alpha: 0.45,
                      ),
                      padding: const EdgeInsets.symmetric(
                        horizontal: 16,
                        vertical: 6,
                      ),
                      child: Text(
                        s.t(
                          '파일이 커서 앞부분만 미리 표시합니다. 전체 내용은 Downloads 폴더나 외부 앱에서 확인하세요.',
                          'Large file truncated for preview. Open externally or check Downloads for full content.',
                        ),
                        style: const TextStyle(fontSize: 11),
                      ),
                    ),
                  Expanded(
                    child: SingleChildScrollView(
                      padding: const EdgeInsets.all(16),
                      child: SelectableText(
                        text,
                        style: const TextStyle(
                          fontFamily: 'monospace',
                          fontSize: 13,
                          height: 1.45,
                        ),
                      ),
                    ),
                  ),
                ],
              ),
              ),
            );
          },
        );
      },
    );
  }

  /// Opens an already-downloaded file. Returns `'in_app'` if opened in the
  /// in-app text viewer, `'external'` if launched in an external Android app,
  /// or `null` if no viewer could open it.
  Future<String?> _openSavedAttachment(
    FileDownloadResult saved,
    MessageAttachment att, {
    bool forceExternal = false,
  }) async {
    if (saved.uri.isEmpty) return null;
    final savedName = saved.filename.isNotEmpty ? saved.filename : att.name;
    final savedMime = saved.mimeType.isNotEmpty ? saved.mimeType : att.mime;

    if (!forceExternal && _isTextPreviewableFile(savedName, savedMime)) {
      final preview = await _mediaViewer.readDownloadedText(uri: saved.uri);
      if (preview.ok && mounted) {
        unawaited(
          _showDownloadedTextSheet(
            filename: savedName,
            uri: saved.uri,
            mimeType: savedMime,
            text: preview.text,
            truncated: preview.truncated,
          ),
        );
        return 'in_app';
      }
    }

    final opened = await _mediaViewer.openDownloadedFile(
      uri: saved.uri,
      mimeType: savedMime,
      filename: savedName,
    );
    if (opened) return 'external';

    // Last-chance fallback: if the file wasn't recognized by extension/MIME
    // (e.g. a plain-text file with no extension) and no external app handles it,
    // check whether it is readable UTF-8 text and preview it in-app.
    if (!forceExternal) {
      final preview = await _mediaViewer.readDownloadedText(uri: saved.uri);
      if (preview.ok && mounted) {
        unawaited(
          _showDownloadedTextSheet(
            filename: savedName,
            uri: saved.uri,
            mimeType: savedMime,
            text: preview.text,
            truncated: preview.truncated,
          ),
        );
        return 'in_app';
      }
    }
    return null;
  }

  Future<void> _openAttachment(MessageAttachment att, {String? kind}) async {
    final inlineUrl = widget.controller.client?.attachmentUrl(
      att.id,
      inline: true,
    );
    final downloadUrl = widget.controller.client?.attachmentUrl(
      att.id,
      inline: false,
    );
    if (downloadUrl == null) return;

    final resolvedKind =
        kind ??
        (att.isVideo
            ? 'video'
            : att.isAudio
            ? 'audio'
            : att.isImage
            ? 'image'
            : 'file');

    // On Android (when no custom test launcher is injected), download regular
    // files directly via native authenticated HTTP into Android Downloads and
    // open them right away, and open videos/audio/images/HTML inside the
    // authenticated MediaViewerActivity so Cloudflare Access cookies, Bearer
    // tokens, and User-Agent headers work.
    final hub = widget.controller.activeHub;
    final cookie = hub?.extraHeaders['Cookie'] ?? '';
    final userAgent = hub?.extraHeaders['User-Agent'] ?? '';
    final authToken = hub?.token ?? '';
    final cfId = hub?.cfAccessClientId ?? '';
    final cfSecret = hub?.cfAccessClientSecret ?? '';
    final isHtmlDoc =
        att.mime.toLowerCase() == 'text/html' ||
        att.name.toLowerCase().endsWith('.html') ||
        att.name.toLowerCase().endsWith('.htm');

    if (widget.attachmentLauncher == null && _mediaViewer.isSupported) {
      if (resolvedKind == 'file' && !isHtmlDoc) {
        final s = AppStrings.of(context, widget.controller);
        final messenger = ScaffoldMessenger.of(context);

        final cached = _downloadedFiles[att.id];
        if (cached != null && cached.uri.isNotEmpty) {
          final cachedMode = await _openSavedAttachment(cached, att);
          if (cachedMode != null) return;
          _downloadedFiles.remove(att.id);
        }

        messenger
          ..hideCurrentSnackBar()
          ..showSnackBar(
            SnackBar(
              duration: const Duration(seconds: 2),
              content: Text(
                s.t('다운로드 중: ${att.name}…', 'Downloading: ${att.name}…'),
              ),
            ),
          );
        final res = await _mediaViewer.downloadFile(
          url: downloadUrl,
          filename: att.name,
          mimeType: att.mime,
          cookie: cookie,
          authToken: authToken,
          userAgent: userAgent,
          cfClientId: cfId,
          cfClientSecret: cfSecret,
        );
        if (!mounted) return;
        messenger.hideCurrentSnackBar();
        if (res.ok) {
          if (res.uri.isNotEmpty) {
            _mutate(() => _downloadedFiles[att.id] = res);
          }
          final savedName = res.filename.isNotEmpty ? res.filename : att.name;
          final openedMode = res.uri.isNotEmpty
              ? await _openSavedAttachment(res, att)
              : null;
          if (!mounted) return;
          if (openedMode == 'in_app') {
            return;
          }
          messenger.showSnackBar(
            SnackBar(
              duration: const Duration(seconds: 5),
              persist: false,
              content: Text(
                openedMode == 'external'
                    ? s.t(
                        '다운로드 완료 (Downloads): $savedName',
                        'Downloaded to Downloads: $savedName',
                      )
                    : s.t(
                        'Downloads에 저장됨 ($savedName) · 열 수 있는 앱이 없습니다',
                        'Saved to Downloads ($savedName) · No app to open this file',
                      ),
              ),
              action: res.uri.isNotEmpty
                  ? SnackBarAction(
                      label: s.t('열기', 'Open'),
                      onPressed: () {
                        unawaited(
                          _openSavedAttachment(res, att, forceExternal: true),
                        );
                      },
                    )
                  : null,
            ),
          );
          return;
        }
        if (res.error != 'missing_plugin' &&
            res.error != 'unsupported_platform') {
          messenger.showSnackBar(
            SnackBar(
              content: Text(
                s.t(
                  '다운로드 실패: ${res.error.isNotEmpty ? res.error : att.name}',
                  'Download failed: ${res.error.isNotEmpty ? res.error : att.name}',
                ),
              ),
            ),
          );
          return;
        }
      } else {
        final openedInApp = await _mediaViewer.openMedia(
          url: inlineUrl ?? downloadUrl,
          downloadUrl: downloadUrl,
          title: att.name,
          kind: resolvedKind,
          cookie: cookie,
          authToken: authToken,
          userAgent: userAgent,
          cfClientId: cfId,
          cfClientSecret: cfSecret,
        );
        if (openedInApp) return;
      }
    }

    // External apps cannot send `Authorization: Bearer`, and the download URL
    // carries the hub token in its query, so never hand it to them. (Demo
    // attachments are public placeholders.)
    if (authToken.trim().isNotEmpty && !widget.controller.isDemoMode) {
      if (!mounted) return;
      final s = AppStrings.of(context, widget.controller);
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            content: Text(
              s.t(
                '보호된 첨부파일은 외부 앱으로 열 수 없습니다. 웹 대시보드에서 확인해 주세요: ${att.name}',
                'Protected attachments cannot open in an external app. Use the web dashboard: ${att.name}',
              ),
            ),
          ),
        );
      return;
    }

    final launcher =
        widget.attachmentLauncher ??
        (uri) => launchUrl(uri, mode: LaunchMode.externalApplication);
    var opened = false;
    try {
      opened = await launcher(Uri.parse(downloadUrl));
    } catch (_) {}
    if (!mounted || opened) return;
    final s = AppStrings.of(context, widget.controller);
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(
          s.t(
            '첨부파일을 열 수 없습니다: ${att.name}',
            'Could not open attachment: ${att.name}',
          ),
        ),
      ),
    );
  }

  Future<void> _send({
    String? overrideText,
    int? overrideReplyToId,
    String? overrideReplyToSenderId,
  }) async {
    if (_voiceActive) {
      await _stopVoiceInput();
    }
    final text = (overrideText ?? _textCtrl.text).trim();
    final attachments = overrideText != null
        ? const <PendingAttachment>[]
        : List<PendingAttachment>.unmodifiable(_pendingAttachments);
    if (text.isEmpty && attachments.isEmpty) return;

    // Issue #208: a `direct:<id>` room whose peer never registered (an external
    // system notice thread, e.g. `teamd-hub` opened from the CEO inbox) can
    // never accept a reply. Fail fast with the explicit Korean reason once the
    // peer roster is loaded; before that the hub's structured 404 still shows
    // the same message through [_handleSendError].
    if (widget.roomId.startsWith('direct:')) {
      final directTargetId = widget.roomId.substring(7);
      final directTargetRegistered =
          directTargetId == 'hubbot' ||
          directTargetId == 'dashboard' ||
          widget.controller.peerById(directTargetId) != null;
      if (!directTargetRegistered &&
          widget.controller.peers.isNotEmpty) {
        if (!mounted) return;
        final s = AppStrings.of(context, widget.controller);
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 4),
            persist: false,
            content: Text(
              s.t(
                '등록되지 않은 발신자라 직접 답장할 수 없습니다',
                'Cannot reply directly: the sender is not registered',
              ),
            ),
          ),
        );
        return;
      }
    }

    final effectiveReplyToId = overrideReplyToId ?? _replyTo?.id;
    final effectiveReplyToSenderId = overrideReplyToId != null
        ? overrideReplyToSenderId
        : _replyTo?.fromId;

    // Attachment uploads keep pending chips in the composer on failure so the
    // user can retry upload directly; text-only messages use optimistic overlay.
    if (attachments.isEmpty) {
      final opt = _OptimisticMessage(
        localId: 'opt-${++_optimisticSeq}',
        text: text,
        createdAt: DateTime.now(),
        replyToId: effectiveReplyToId,
        replyToSenderId: effectiveReplyToSenderId,
        createTask: overrideText != null ? false : _createTask,
        mentionPeerIds: _mentionIds.isEmpty ? null : _mentionIds.toList(),
        includeOfflineInAll: _allIncludeOffline,
      );
      if (overrideText == null) {
        _suppressDraftListener = true;
        _textCtrl.clear();
        _suppressDraftListener = false;
        _clearDraftImmediately();
      }
      _mutate(() {
        _firstUnreadMsgId = null;
        _landedAtUnreadDivider = false;
        if (overrideText == null) {
          _replyTo = null;
          _createTask = false;
          _mentionIds.clear();
          _mentionStart = -1;
          _mentionEnd = -1;
          _mentionQuery = '';
          _slashStart = -1;
          _slashEnd = -1;
          _slashQuery = '';
          _slashManualOpen = false;
        }
        _optimisticMessages.add(opt);
      });
      _scrollToBottom();
      await _dispatchOptimisticMessage(opt);
      return;
    }

    if (_sending) return;
    _mutate(() {
      _sending = true;
      _firstUnreadMsgId = null;
      _landedAtUnreadDivider = false;
    });
    try {
      await widget.controller.sendRoomMessage(
        roomId: widget.roomId,
        text: text,
        replyToId: effectiveReplyToId,
        replyToSenderId: effectiveReplyToSenderId,
        createTask: overrideText != null ? false : _createTask,
        mentionPeerIds: _mentionIds.isEmpty ? null : _mentionIds.toList(),
        attachments: attachments,
        includeOfflineInAll: _allIncludeOffline,
      );
      if (overrideText == null) {
        _suppressDraftListener = true;
        _textCtrl.clear();
        _suppressDraftListener = false;
        _clearDraftImmediately();
        _mutate(() {
          _replyTo = null;
          _createTask = false;
          _mentionIds.clear();
          _pendingAttachments.clear();
          _mentionStart = -1;
          _mentionEnd = -1;
          _mentionQuery = '';
          _slashStart = -1;
          _slashEnd = -1;
          _slashQuery = '';
          _slashManualOpen = false;
        });
      }
      _scrollToBottom();
    } catch (e) {
      if (!mounted) return;
      _handleSendError(e, showGenericSnackBar: true);
    } finally {
      if (mounted) _mutate(() => _sending = false);
    }
  }

  Future<void> _dispatchOptimisticMessage(_OptimisticMessage opt) async {
    try {
      await widget.controller.sendRoomMessage(
        roomId: widget.roomId,
        text: opt.text,
        replyToId: opt.replyToId,
        replyToSenderId: opt.replyToSenderId,
        createTask: opt.createTask,
        mentionPeerIds: opt.mentionPeerIds,
        includeOfflineInAll: opt.includeOfflineInAll,
      );
      if (!mounted) return;
      _mutate(() {
        _optimisticMessages.removeWhere((e) => e.localId == opt.localId);
      });
      _scrollToBottom();
    } catch (e) {
      if (!mounted) return;
      final isAuthErr = _handleSendError(e, showGenericSnackBar: false);
      _mutate(() {
        opt.status = _OptimisticSendStatus.failed;
        opt.errorText = isAuthErr
            ? null
            : (e is HubApiException
                  ? e.message
                  : AppStrings.of(context, widget.controller).t(
                      '허브에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주세요.',
                      'Could not reach the hub. Please try again shortly.',
                    ));
      });
    }
  }

  /// Why a message was not sent, under its bubble.
  Widget _buildSendFailureReason(_OptimisticMessage opt, Color color) {
    final reason = (opt.errorText ?? '').trim();
    if (reason.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(top: 3, right: 2),
      child: Text(
        reason,
        key: ValueKey('optimistic-reason-${opt.localId}'),
        textAlign: TextAlign.end,
        maxLines: 3,
        overflow: TextOverflow.ellipsis,
        style: TextStyle(fontSize: 11, color: color),
      ),
    );
  }

  Future<void> _retryOptimisticMessage(_OptimisticMessage opt) async {
    if (opt.status == _OptimisticSendStatus.sending) return;
    _mutate(() {
      opt.status = _OptimisticSendStatus.sending;
      opt.errorText = null;
    });
    await _dispatchOptimisticMessage(opt);
  }

  void _discardOptimisticMessage(_OptimisticMessage opt) {
    _mutate(() {
      _optimisticMessages.removeWhere((e) => e.localId == opt.localId);
    });
  }

  /// Issue #208: the hub rejects replies aimed at a `direct:` room whose
  /// sender never registered with a structured 404 (`reason:
  /// "unregistered_sender"`, legacy `peer_not_found` / "Peer not found"
  /// bodies). `HubApiException` only carries the human-readable message, so the
  /// Korean reason text and the legacy markers are matched on the message.
  bool _isUnregisteredDirectSenderError(Object e) {
    if (e is! HubApiException || e.statusCode != 404) return false;
    return e.message.contains('등록되지 않은 발신자') ||
        e.message.contains('unregistered_sender') ||
        e.message.contains('peer_not_found') ||
        e.message.contains('Peer not found');
  }

  bool _handleSendError(Object e, {required bool showGenericSnackBar}) {
    final s = AppStrings.of(context, widget.controller);
    final isAuthErr =
        e is HubApiException &&
        (e.authGate != AuthGateType.none ||
            e.statusCode == 401 ||
            e.statusCode == 403);
    if (isAuthErr) {
      widget.controller.recordApiAuthFailure(e);
    }
    // Issue #208: surface the explicit Korean reason as a snackbar even on the
    // optimistic send path (which otherwise stays quiet and only marks the
    // bubble failed) so the CEO never sees the opaque `전송 실패: ...` fallback
    // when replying to an unregistered external sender (e.g. `teamd-hub`).
    if (!isAuthErr && _isUnregisteredDirectSenderError(e)) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 4),
          persist: false,
          content: Text(
            s.t(
              '등록되지 않은 발신자라 직접 답장할 수 없습니다',
              'Cannot reply directly: the sender is not registered',
            ),
          ),
        ),
      );
      return false;
    }
    if (!isAuthErr && !showGenericSnackBar) return false;
    final activeHub = widget.controller.activeHub;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        duration: Duration(seconds: isAuthErr ? 6 : 4),
        persist: false,
        content: Text(
          isAuthErr
              ? s.t(
                  '인증이 만료되어 전송하지 못했습니다. 다시 로그인해 주세요.',
                  'Authentication expired — sign in again to send.',
                )
              : s.t('전송 실패: $e', 'Send failed: $e'),
        ),
        action: isAuthErr && activeHub != null && !widget.controller.isDemoMode
            ? SnackBarAction(
                label: s.t('다시 로그인', 'Sign In'),
                onPressed: () {
                  unawaited(_openReauthFromChat(activeHub, e.authGate));
                },
              )
            : null,
      ),
    );
    return isAuthErr;
  }

  Future<void> _openReauthFromChat(HubProfile hub, AuthGateType gate) async {
    if ((gate == AuthGateType.cloudflareAccess ||
            gate == AuthGateType.customProxy) &&
        widget.controller.supportsInteractiveWebLogin) {
      final ok = await runHubWebReauth(context, widget.controller, hub);
      if (ok || !mounted) return;
    }
    if (!mounted) return;
    await showHubAuthSheet(context, widget.controller, hub, detectedGate: gate);
  }

  Future<void> _sendQuickChoice(ChatMessage sourceMsg, String choice) async {
    if (_sending || _consumedChoiceMsgIds.contains(sourceMsg.id)) return;
    _mutate(() => _consumedChoiceMsgIds.add(sourceMsg.id));
    await _send(
      overrideText: choice,
      overrideReplyToId: sourceMsg.id,
      overrideReplyToSenderId: sourceMsg.fromId,
    );
  }

  HumanApproval? _approvalForMessage(ChatMessage m) {
    for (final approval in widget.controller.approvals) {
      if (approval.relayMessageId == m.id) return approval;
    }
    final match =
        RegExp(r'\[승인요청\s*#(\d+)\]').firstMatch(m.text) ??
        RegExp(
          r'\[Approval Request\s*#(\d+)\]',
          caseSensitive: false,
        ).firstMatch(m.text);
    if (match == null) return null;
    final id = int.tryParse(match.group(1) ?? '');
    if (id == null) return null;
    for (final approval in widget.controller.approvals) {
      if (approval.id == id) return approval;
    }
    return null;
  }

  Future<void> _decideApproval(
    HumanApproval approval,
    String decision, {
    String? note,
    String? selectedOption,
    List<String>? selectedOptions,
    String? otherText,
    Map<String, dynamic>? answers,
  }) async {
    if (_submittingApprovalIds.contains(approval.id)) return;
    if (approval.requiresVaultAdmin &&
        !widget.controller.isVaultUnlocked) {
      final token = await promptVaultAdminUnlock(
        context,
        widget.controller,
      );
      if (token == null || !mounted) return;
    }
    _mutate(() => _submittingApprovalIds.add(approval.id));
    try {
      await widget.controller.decideApproval(
        approval.id,
        decision: decision,
        note: note,
        selectedOption: selectedOption,
        selectedOptions: selectedOptions,
        otherText: otherText,
        answers: answers,
        vaultAdminToken: widget.controller.vaultAdminToken,
        secretCapable: approval.hasSecretFields,
      );
    } catch (e) {
      if (!mounted) return;
      final s = AppStrings.of(context, widget.controller);
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(s.t('승인 처리 실패: $e', 'Approval failed: $e'))),
      );
    } finally {
      if (mounted) {
        _mutate(() => _submittingApprovalIds.remove(approval.id));
      }
    }
  }

  Future<void> _showReviseApprovalDialog(HumanApproval approval) async {
    final s = AppStrings.of(context, widget.controller);
    final confirmedNote = await showDialog<String>(
      context: context,
      builder: (_) => _ReviseApprovalDialog(
        approvalId: approval.id,
        title: s.t('수정 요청', 'Request revision'),
        labelText: s.t('수정 메모', 'Revision note'),
        hintText: s.t(
          '어떻게 바꿔야 하는지 적어 주세요.',
          'Describe what should change.',
        ),
        emptyErrorText: s.t(
          '수정 내용을 입력해 주세요.',
          'Please enter a revision note.',
        ),
        cancelLabel: s.t('취소', 'Cancel'),
        sendLabel: s.t('보내기', 'Send'),
      ),
    );
    if (confirmedNote == null || confirmedNote.isEmpty || !mounted) return;
    await _decideApproval(approval, 'revised', note: confirmedNote);
  }

  String _approvalStatusLabel(AppStrings s, String status) {
    return switch (status.trim().toLowerCase()) {
      'pending' => s.t('승인 대기', 'Pending'),
      'approved' || 'approve' => s.t('승인됨', 'Approved'),
      'rejected' || 'reject' => s.t('거절됨', 'Rejected'),
      'revision_requested' ||
      'revise' ||
      'revised' => s.t('수정 요청됨', 'Revision requested'),
      'cancelled' || 'canceled' => s.t('취소됨', 'Cancelled'),
      _ => status,
    };
  }

  Color _approvalStatusColor(HumanApproval approval, bool isDark) {
    if (approval.isPending) return AppColors.amber;
    if (approval.isCancelled) {
      return isDark ? AppColors.darkMuted : AppColors.lightMuted;
    }
    return switch (approval.status.trim().toLowerCase()) {
      'approved' || 'approve' => AppColors.emerald,
      'rejected' || 'reject' => AppColors.rose,
      _ => AppColors.violet,
    };
  }

  Widget _buildApprovalCard(AppStrings s, HumanApproval approval, bool isDark) {
    final color = _approvalStatusColor(approval, isDark);
    final submitting = _submittingApprovalIds.contains(approval.id);
    // Server-provided options (>= 2) turn a pending card into a multi-choice
    // card; classic approvals keep the exact legacy [승인][거절][수정 요청] row.
    final showChoiceButtons =
        approval.isPending && approval.options.length >= 2;
    // Interactive forms (multi-select, allow-other, or typed fields) replace
    // the legacy choice/action rows; legacy options-only cards are unchanged.
    final usesInteractiveForm =
        approval.fields.isNotEmpty ||
        approval.multiSelect ||
        approval.allowOther ||
        approval.vaultLease != null;
    final selectedOption = approval.selectedOption?.trim() ?? '';
    final decisionNote = approval.decisionNote?.trim() ?? '';
    final fromBotRoom =
        approval.sourceRoomId.trim().isNotEmpty &&
        !approval.sourceRoomId.startsWith('direct:');
    return Container(
      key: ValueKey('approval-card-${approval.id}'),
      width: double.infinity,
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: isDark
            ? Colors.black.withValues(alpha: 0.20)
            : Colors.white.withValues(alpha: 0.78),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: color.withValues(alpha: 0.42), width: 0.9),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 5,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
                decoration: BoxDecoration(
                  color: color.withValues(alpha: 0.14),
                  borderRadius: BorderRadius.circular(999),
                ),
                child: Text(
                  _approvalStatusLabel(s, approval.status),
                  style: TextStyle(
                    fontSize: 10.5,
                    fontWeight: FontWeight.w800,
                    color: color,
                  ),
                ),
              ),
              if (fromBotRoom)
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 7,
                    vertical: 3,
                  ),
                  decoration: BoxDecoration(
                    color: AppColors.violet.withValues(alpha: 0.12),
                    borderRadius: BorderRadius.circular(999),
                  ),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      const BotAvatarWidget(
                        key: ValueKey('approval-relayed-hubbot-icon'),
                        peerId: 'hubbot',
                        size: 18,
                        animate: false,
                      ),
                      const SizedBox(width: 4),
                      Flexible(
                        child: Text(
                          s.t('봇 대화방에서 전달됨', 'Relayed from bot room'),
                          style: const TextStyle(
                            fontSize: 10.5,
                            fontWeight: FontWeight.w700,
                            color: AppColors.violet,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
            ],
          ),
          const SizedBox(height: 7),
          Text(
            approval.title,
            style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w800),
          ),
          if (approval.summary.trim().isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              approval.summary,
              style: TextStyle(
                fontSize: 12,
                height: 1.34,
                color: isDark ? AppColors.darkSoft : AppColors.lightMuted,
              ),
            ),
          ],
          if (!approval.isPending && selectedOption.isNotEmpty) ...[
            const SizedBox(height: 6),
            Container(
              key: ValueKey('approval-selected-${approval.id}'),
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
              decoration: BoxDecoration(
                color: color.withValues(alpha: 0.10),
                borderRadius: BorderRadius.circular(8),
                border: Border.all(
                  color: color.withValues(alpha: 0.32),
                  width: 0.8,
                ),
              ),
              child: Text(
                s.t('선택: $selectedOption', 'Selected: $selectedOption'),
                style: TextStyle(
                  fontSize: 12,
                  height: 1.32,
                  fontWeight: FontWeight.w800,
                  color: color,
                ),
              ),
            ),
          ],
          if (!approval.isPending &&
              decisionNote.isNotEmpty &&
              decisionNote != selectedOption) ...[
            const SizedBox(height: 6),
            Text(
              s.t('메모: $decisionNote', 'Note: $decisionNote'),
              style: const TextStyle(fontSize: 11.5, height: 1.3),
            ),
          ],
          if (usesInteractiveForm &&
              (approval.isPending || approval.answers != null)) ...[
            const SizedBox(height: 9),
            ApprovalFormWidget(
              key: ValueKey('approval-form-${approval.id}'),
              approval: approval,
              draft: widget.controller.draftForApproval(approval.id),
              submitting: submitting,
              strings: s,
              onDecide:
                  ({
                    required decision,
                    note,
                    selectedOption,
                    selectedOptions,
                    otherText,
                    answers,
                  }) => _decideApproval(
                    approval,
                    decision,
                    note: note,
                    selectedOption: selectedOption,
                    selectedOptions: selectedOptions,
                    otherText: otherText,
                    answers: answers,
                  ),
              onRequestVaultUnlock: () async {
                final token = await promptVaultAdminUnlock(
                  context,
                  widget.controller,
                );
                return token != null;
              },
              onRevise: () =>
                  _showReviseApprovalDialog(approval),
            ),
          ] else if (showChoiceButtons) ...[
            ..._buildApprovalChoiceSection(s, approval, submitting, isDark),
          ] else if (approval.isPending) ...[
            const SizedBox(height: 9),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                FilledButton(
                  key: ValueKey('approval-approve-${approval.id}'),
                  style: FilledButton.styleFrom(
                    backgroundColor: AppColors.emerald,
                    minimumSize: const Size(0, 32),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 12,
                      vertical: 6,
                    ),
                  ),
                  onPressed: submitting
                      ? null
                      : () => _decideApproval(approval, 'approved'),
                  child: Text(
                    s.t('승인', 'Approve'),
                    style: const TextStyle(fontSize: 12),
                  ),
                ),
                OutlinedButton(
                  key: ValueKey('approval-reject-${approval.id}'),
                  style: OutlinedButton.styleFrom(
                    foregroundColor: AppColors.rose,
                    minimumSize: const Size(0, 32),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 12,
                      vertical: 6,
                    ),
                  ),
                  onPressed: submitting
                      ? null
                      : () => _decideApproval(approval, 'rejected'),
                  child: Text(
                    s.t('거절', 'Reject'),
                    style: const TextStyle(fontSize: 12),
                  ),
                ),
                OutlinedButton(
                  key: ValueKey('approval-revise-${approval.id}'),
                  style: OutlinedButton.styleFrom(
                    minimumSize: const Size(0, 32),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 12,
                      vertical: 6,
                    ),
                  ),
                  onPressed: submitting
                      ? null
                      : () => _showReviseApprovalDialog(approval),
                  child: Text(
                    s.t('수정 요청', 'Revise'),
                    style: const TextStyle(fontSize: 12),
                  ),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }

  /// Multi-choice section for pending approvals with server-provided
  /// `options`: full-width option buttons (>= 48dp, wrapping gracefully for
  /// long Korean labels), a subtle divider, then a quiet secondary
  /// [거절] / [직접 입력 / 수정 요청] row that both keep a 48dp tap target.
  List<Widget> _buildApprovalChoiceSection(
    AppStrings s,
    HumanApproval approval,
    bool submitting,
    bool isDark,
  ) {
    return [
      const SizedBox(height: 9),
      for (var i = 0; i < approval.options.length; i++) ...[
        if (i > 0) const SizedBox(height: 6),
        _buildApprovalOptionButton(s, approval, i, submitting),
      ],
      const SizedBox(height: 10),
      Divider(
        height: 1,
        thickness: 0.8,
        color: isDark
            ? Colors.white.withValues(alpha: 0.08)
            : Colors.black.withValues(alpha: 0.07),
      ),
      const SizedBox(height: 8),
      Row(
        children: [
          Expanded(
            child: OutlinedButton(
              key: ValueKey('approval-reject-${approval.id}'),
              style: OutlinedButton.styleFrom(
                foregroundColor: AppColors.rose,
                minimumSize: const Size(0, 48),
                padding: const EdgeInsets.symmetric(horizontal: 10),
              ),
              onPressed: submitting
                  ? null
                  : () => _decideApproval(approval, 'rejected'),
              child: Text(
                s.t('거절', 'Reject'),
                style: const TextStyle(fontSize: 12),
                textAlign: TextAlign.center,
              ),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: OutlinedButton(
              key: ValueKey('approval-revise-${approval.id}'),
              style: OutlinedButton.styleFrom(
                minimumSize: const Size(0, 48),
                padding: const EdgeInsets.symmetric(horizontal: 10),
              ),
              onPressed: submitting
                  ? null
                  : () => _showReviseApprovalDialog(approval),
              child: Text(
                s.t('직접 입력 / 수정 요청', 'Custom note / Revise'),
                style: const TextStyle(fontSize: 12),
                textAlign: TextAlign.center,
              ),
            ),
          ),
        ],
      ),
    ];
  }

  /// One full-width choice button. The first option is emphasized — filled
  /// emerald when its label marks it as recommended (추천/recommended), tonal
  /// otherwise — and remaining options render as outlined buttons. All grow
  /// vertically so wrapped multi-line labels never clip.
  Widget _buildApprovalOptionButton(
    AppStrings s,
    HumanApproval approval,
    int index,
    bool submitting,
  ) {
    final label = approval.options[index].trim();
    final recommended =
        label.contains('추천') ||
        label.toLowerCase().contains('recommended');
    final onPressed = submitting
        ? null
        : () => _decideApproval(approval, 'approved', selectedOption: label);
    final labelStyle = TextStyle(
      fontSize: 12.5,
      height: 1.3,
      fontWeight: index == 0 ? FontWeight.w700 : FontWeight.w600,
    );
    if (index == 0) {
      // Recommended first option: filled emerald. Otherwise tonal, so the
      // emphasized pick still reads softer than the primary action color.
      final recommendedStyle = FilledButton.styleFrom(
        backgroundColor: AppColors.emerald,
        foregroundColor: Colors.white,
        minimumSize: const Size(double.infinity, 48),
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
        alignment: Alignment.centerLeft,
      );
      final tonalStyle = FilledButton.styleFrom(
        minimumSize: const Size(double.infinity, 48),
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
        alignment: Alignment.centerLeft,
      );
      return recommended
          ? FilledButton(
              key: ValueKey('approval-option-${approval.id}-$index'),
              style: recommendedStyle,
              onPressed: onPressed,
              child: Text(
                label,
                style: labelStyle,
                textAlign: TextAlign.start,
              ),
            )
          : FilledButton.tonal(
              key: ValueKey('approval-option-${approval.id}-$index'),
              style: tonalStyle,
              onPressed: onPressed,
              child: Text(
                label,
                style: labelStyle,
                textAlign: TextAlign.start,
              ),
            );
    }
    return OutlinedButton(
      key: ValueKey('approval-option-${approval.id}-$index'),
      style: OutlinedButton.styleFrom(
        minimumSize: const Size(double.infinity, 48),
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
        alignment: Alignment.centerLeft,
      ),
      onPressed: onPressed,
      child: Text(label, style: labelStyle, textAlign: TextAlign.start),
    );
  }

  String _formatClock(String iso, AppStrings s) {
    try {
      final dt = DateTime.parse(iso).toLocal();
      final h12 = dt.hour % 12 == 0 ? 12 : dt.hour % 12;
      final mm = dt.minute.toString().padLeft(2, '0');
      final isAm = dt.hour < 12;
      if (s.isEnglish) return '$h12:$mm ${isAm ? 'AM' : 'PM'}';
      return '${isAm ? '오전' : '오후'} $h12:$mm';
    } catch (_) {
      return '';
    }
  }

  String _dateKey(String iso) {
    try {
      final dt = DateTime.parse(iso).toLocal();
      return '${dt.year}-${dt.month}-${dt.day}';
    } catch (_) {
      return '';
    }
  }

  DateTime? _parseMessageTime(String iso) {
    try {
      return DateTime.parse(iso).toLocal();
    } catch (_) {
      return null;
    }
  }

  bool _withinGroupWindow(
    DateTime? prevTime,
    DateTime? curTime, [
    Duration window = const Duration(minutes: 5),
  ]) {
    if (prevTime == null || curTime == null) return false;
    final diff = curTime.difference(prevTime);
    if (diff.isNegative) return false;
    return diff <= window;
  }

  bool _isTimeGap(DateTime? prevTime, DateTime? curTime) {
    if (prevTime == null || curTime == null) return false;
    return curTime.difference(prevTime) >= const Duration(minutes: 30);
  }

  String _formatTimeGapClock(DateTime dt) {
    return DateFormat('HH:mm').format(dt);
  }

  String _formatDateBadge(String iso, AppStrings s, {DateTime? now}) {
    try {
      final dt = DateTime.parse(iso).toLocal();
      final ref = (now ?? DateTime.now()).toLocal();
      bool sameDay(DateTime a, DateTime b) =>
          a.year == b.year && a.month == b.month && a.day == b.day;
      final yesterday = DateTime(ref.year, ref.month, ref.day - 1);
      if (s.isEnglish) {
        final short = DateFormat('EEE, MMM d').format(dt);
        if (sameDay(dt, ref)) return 'Today · $short';
        if (sameDay(dt, yesterday)) return 'Yesterday · $short';
        return DateFormat('EEE, MMM d, y').format(dt);
      }
      const weekdays = ['월', '화', '수', '목', '금', '토', '일'];
      final wd = weekdays[(dt.weekday - 1).clamp(0, 6)];
      if (sameDay(dt, ref)) return '오늘 · ${dt.month}월 ${dt.day}일 ($wd)';
      if (sameDay(dt, yesterday)) return '어제 · ${dt.month}월 ${dt.day}일 ($wd)';
      return '${dt.year}년 ${dt.month}월 ${dt.day}일 ($wd)';
    } catch (_) {
      return '';
    }
  }

  String _monogram(String name) {
    final clean = name.trim();
    if (clean.isEmpty) return '?';
    final runes = clean.runes.toList();
    if (runes.first >= 0xAC00 && runes.first <= 0xD7A3) {
      return String.fromCharCodes(runes.take(2));
    }
    return String.fromCharCode(runes.first).toUpperCase();
  }

  String _senderGroupKey(TimelineMessage item, bool isGroup) {
    if (item.fromMe) return '__ME__';
    final m = item.primary;
    final target =
        (isGroup &&
            item.recipients.length == 1 &&
            !widget.controller.isMySender(m.toId))
        ? ':${m.toId}'
        : '';
    return '${m.fromId}$target';
  }

  void _openMarkdownLink(String rawUrl, {String? label}) {
    unawaited(
      showLinkSafetySheet(
        context,
        widget.controller,
        url: rawUrl,
        linkLabel: label,
        urlLauncher: widget.attachmentLauncher,
      ),
    );
  }

  void _syncComposerAutocompletes() {
    _mutate(() {
      if (!_syncMentionAutocomplete()) {
        _syncSlashAutocomplete();
      }
    });
  }

  bool _syncMentionAutocomplete() {
    final isMulti =
        widget.roomId == 'all' ||
        widget.roomId.startsWith('grp:') ||
        widget.roomId.startsWith('task:') ||
        widget.roomId.startsWith('peer:');
    if (!isMulti) {
      _mentionStart = -1;
      _mentionEnd = -1;
      _mentionQuery = '';
      return false;
    }
    final text = _textCtrl.text;
    final sel = _textCtrl.selection;
    final pos = sel.isValid && sel.baseOffset >= 0
        ? sel.baseOffset.clamp(0, text.length)
        : text.length;
    final before = text.substring(0, pos);
    final match = RegExp(r'(^|\s)(@[^\s@]*)$').firstMatch(before);
    if (match == null) {
      _mentionStart = -1;
      _mentionEnd = -1;
      _mentionQuery = '';
      return false;
    }
    final token = match.group(2)!;
    final start = pos - token.length;
    final query = token.substring(1);
    _mentionStart = start;
    _mentionEnd = pos;
    _mentionQuery = query;
    _slashStart = -1;
    _slashEnd = -1;
    _slashQuery = '';
    _slashManualOpen = false;
    return true;
  }

  void _syncSlashAutocomplete() {
    if (widget.roomId == 'history' || _mentionStart >= 0) {
      _slashStart = -1;
      _slashEnd = -1;
      _slashQuery = '';
      _slashManualOpen = false;
      return;
    }
    final val = _textCtrl.value;
    if (val.composing.isValid && !val.composing.isCollapsed) {
      return;
    }
    final text = val.text;
    final sel = val.selection;
    final pos = sel.isValid && sel.baseOffset >= 0
        ? sel.baseOffset.clamp(0, text.length)
        : text.length;
    final before = text.substring(0, pos);
    final match = _slashTriggerRe.firstMatch(before);
    if (match == null) {
      _slashStart = -1;
      _slashEnd = -1;
      _slashQuery = '';
      _slashManualOpen = false;
      return;
    }
    final token = match.group(1)!;
    final start = pos - token.length;
    final query = token.substring(1);
    _slashStart = start;
    _slashEnd = pos;
    _slashQuery = query;
    _slashManualOpen = false;
    _mentionStart = -1;
    _mentionEnd = -1;
    _mentionQuery = '';
  }

  void _toggleSlashMenu() {
    if (widget.roomId == 'history') return;
    final isOpen = _mentionStart < 0 && (_slashStart >= 0 || _slashManualOpen);
    _mutate(() {
      if (isOpen) {
        _slashManualOpen = false;
        _slashStart = -1;
        _slashEnd = -1;
        _slashQuery = '';
      } else {
        _slashManualOpen = true;
        _slashStart = -1;
        _slashEnd = -1;
        _slashQuery = '';
        _mentionStart = -1;
        _mentionEnd = -1;
        _mentionQuery = '';
      }
    });
  }

  List<_SlashMacro> _filteredSlashMacros() {
    if (_slashStart < 0 && !_slashManualOpen) return const [];
    final q = _slashManualOpen ? '' : _slashQuery;
    return _allSlashMacros.where((m) => m.matchesQuery(q)).toList();
  }

  void _insertSlashMacro(_SlashMacro macro, AppStrings s) {
    final val = _textCtrl.value;
    if (val.composing.isValid && !val.composing.isCollapsed) {
      return;
    }
    final prompt = macro.displayPrompt(s);
    final text = val.text;
    String nextText;
    int caret;
    if (_slashStart >= 0 && _slashEnd >= _slashStart) {
      final start = _slashStart.clamp(0, text.length);
      final end = _slashEnd.clamp(start, text.length);
      nextText = text.replaceRange(start, end, prompt);
      caret = start + prompt.length;
    } else {
      final sel = val.selection;
      final insertAt = sel.isValid && sel.baseOffset >= 0
          ? sel.baseOffset.clamp(0, text.length)
          : text.length;
      final needsLeadingSpace =
          insertAt > 0 && !RegExp(r'\s').hasMatch(text[insertAt - 1]);
      final insertion = needsLeadingSpace ? ' $prompt' : prompt;
      nextText = text.replaceRange(insertAt, insertAt, insertion);
      caret = insertAt + insertion.length;
    }
    _textCtrl.value = TextEditingValue(
      text: nextText,
      selection: TextSelection.collapsed(offset: caret),
      composing: TextRange.empty,
    );
    _mutate(() {
      _slashStart = -1;
      _slashEnd = -1;
      _slashQuery = '';
      _slashManualOpen = false;
    });
  }

  List<_MentionCandidate> _buildMentionCandidates(
    AppStrings s,
    List<PeerInfo> members,
  ) {
    if (_mentionStart < 0) return const [];
    final q = _mentionQuery.trim().toLowerCase();
    final out = <_MentionCandidate>[];
    if (q.isEmpty ||
        'all'.startsWith(q) ||
        '전체'.startsWith(q) ||
        '모두'.startsWith(q)) {
      out.add(
        _MentionCandidate(
          isAll: true,
          label: s.isEnglish ? 'all' : '전체',
          subtitle: s.t('방의 모든 대상에게 전송', 'Send to everyone in room'),
        ),
      );
    }
    final sorted = List<PeerInfo>.from(members)
      ..sort((a, b) {
        final oa = a.isOnline ? 0 : 1;
        final ob = b.isOnline ? 0 : 1;
        if (oa != ob) return oa.compareTo(ob);
        return a.label.compareTo(b.label);
      });
    for (final bot in sorted) {
      final label = bot.label.toLowerCase();
      final alias = (bot.alias ?? '').toLowerCase();
      if (q.isEmpty || label.contains(q) || alias.contains(q)) {
        out.add(
          _MentionCandidate(
            peer: bot,
            label: bot.label,
            subtitle: bot.isOnline ? 'ON' : 'OFF',
          ),
        );
      }
    }
    return out;
  }

  void _insertMention(_MentionCandidate item) {
    final text = _textCtrl.text;
    final start = _mentionStart.clamp(0, text.length);
    final end = _mentionEnd.clamp(start, text.length);
    final replacement = '@${item.label} ';
    final nextText = text.replaceRange(start, end, replacement);
    final caret = start + replacement.length;
    _textCtrl.value = TextEditingValue(
      text: nextText,
      selection: TextSelection.collapsed(offset: caret),
    );
    _mutate(() {
      if (item.isAll) {
        _mentionIds.clear();
      } else if (item.peer != null) {
        _mentionIds.add(item.peer!.id);
      }
      _mentionStart = -1;
      _mentionEnd = -1;
      _mentionQuery = '';
    });
  }
}
