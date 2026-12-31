part of '../hubbot_settings_sheet.dart';

extension _HubBotSettingsOptionsPart on _HubBotSettingsSheetState {
  /// Dedicated `'ops'` save intent: ONLY ops/timezone/system-prompt fields.
  Future<void> _saveOps() async {
    final s = AppStrings.of(context, _controller);
    _setSheetState(() {
      _saving = true;
      _feedback = null;
    });
    try {
      final body = <String, dynamic>{
        'confirm_before_action': _confirmBeforeAction,
        if (_worksAlone != null)
          'action_autonomy': _worksAlone! ? 'operator' : 'ask_each',
        if (_deploysAlone != null)
          'deploy_autonomy': _deploysAlone! ? 'verified' : 'ask',
        'auto_welcome': _autoWelcome,
        'proactive_watchdog': _proactiveWatchdog,
        'stall_threshold_minutes': _stallThresholdMinutes(),
        'user_timezone': _userTimezoneCtrl.text.trim(),
        'system_prompt_extra': _systemPromptCtrl.text.trim(),
      };
      final cfg = await _controller.saveHubBotConfig(body);
      if (!mounted) return;
      _setSheetState(() {
        _opsDirty = false;
        _applyConfig(cfg);
      });
      _setFeedback(
        s.t('운영 설정을 저장했습니다.', 'Operating settings saved.'),
      );
    } catch (e) {
      if (!mounted) return;
      _setFeedback(e.toString(), isError: true);
    } finally {
      if (mounted) _setSheetState(() => _saving = false);
    }
  }

  Widget _buildOptionsPane(
    BuildContext context,
    AppStrings s,
    ColorScheme cs,
  ) {
    final skills = _controller.hubBotSkills;
    final defaultGuidelines = _controller.hubBotConfig.defaultGuidelines;
    final resolvedTimezone = _controller.hubBotConfig.resolvedTimezone;
    return Column(
      key: const ValueKey('hubbot-pane-options'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        OutlinedButton.icon(
          key: const ValueKey('hubbot-open-ops-center-btn'),
          style: OutlinedButton.styleFrom(
            minimumSize: const Size(48, 48),
            tapTargetSize: MaterialTapTargetSize.padded,
          ),
          onPressed: _busy
              ? null
              : () => showHubBotOpsSheet(
                  context,
                  _controller,
                  onOpenRoom: (roomId, {approvalId}) => openHubBotOpsRoom(
                    Navigator.of(context),
                    _controller,
                    roomId,
                    approvalId: approvalId,
                  ),
                ),
          icon: const Icon(Icons.hub_outlined, size: 17),
          label: Text(
            s.t('운영 센터 열기', 'Open operations center'),
          ),
        ),
        const SizedBox(height: 10),
        if (skills.isNotEmpty) ...[
          _sectionTitle(s.t('기본 탑재 스킬', 'Built-in skills'), cs),
          const SizedBox(height: 2),
          Text(
            s.t(
              '허브봇이 따르는 운영 규율을 켜고 끕니다.',
              'Toggle the operating disciplines HubBot follows.',
            ),
            style: TextStyle(
              fontSize: 11,
              color: cs.onSurface.withValues(alpha: 0.62),
            ),
          ),
          const SizedBox(height: 2),
          for (final skill in skills)
            SwitchListTile(
              key: ValueKey('hubbot-skill-${skill.id}-switch'),
              contentPadding: EdgeInsets.zero,
              dense: true,
              visualDensity: VisualDensity.compact,
              title: Text(
                skill.label,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w600,
                ),
              ),
              subtitle: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const SizedBox(height: 2),
                  Wrap(
                    spacing: 6,
                    runSpacing: 4,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    children: [
                      if (skill.license.trim().isNotEmpty)
                        _statusChip(
                          skill.license.trim(),
                          AppColors.violet,
                        ),
                      if (skill.category.trim().isNotEmpty)
                        _statusChip(
                          skill.category.trim(),
                          AppColors.emerald,
                        ),
                    ],
                  ),
                  if (skill.summary.trim().isNotEmpty) ...[
                    const SizedBox(height: 3),
                    Text(
                      skill.summary.trim(),
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontSize: 11.5, height: 1.3),
                    ),
                  ],
                ],
              ),
              value: skill.enabled,
              onChanged: _busy
                  ? null
                  : (value) => _toggleSkill(skill, value),
            ),
          const Divider(height: 18),
        ],
        if (_telegramSupported) ...[
          _buildTelegramCard(s, cs, Theme.of(context).brightness == Brightness.dark),
          const SizedBox(height: 12),
        ],
        SwitchListTile(
          key: const ValueKey('hubbot-confirm-before-action-switch'),
          contentPadding: EdgeInsets.zero,
          title: Text(
            s.t('실행 전 확인 받기', 'Confirm before actions'),
            style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
          ),
          subtitle: Text(
            s.t(
              '봇·업무·설정을 바꾸기 전에 먼저 확인을 요청합니다.',
              'Ask for confirmation before changing bots, tasks or settings.',
            ),
            style: const TextStyle(fontSize: 11.5),
          ),
          value: _confirmBeforeAction,
          onChanged: _busy
              ? null
              : (value) => _setSheetState(() { _confirmBeforeAction = value; _markOpsDirty(); }),
        ),
        if (_worksAlone != null)
          SwitchListTile(
            key: const ValueKey('hubbot-works-alone-switch'),
            contentPadding: EdgeInsets.zero,
            title: Text(
              s.t(
                '되돌릴 수 있는 일은 알아서 하기',
                'Finish reversible work without asking',
              ),
              style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
            ),
            subtitle: Text(
              s.t(
                '봇에게 일 시키기, 업무 정리는 묻지 않고 끝냅니다. 돈, 삭제, 외부 발행·발송, 배포, 비밀값은 계속 묻습니다.',
                'Instructing your bots and tidying tasks need no card. Money, deletion, publishing or sending outside, deploys and secrets still ask.',
              ),
              style: const TextStyle(fontSize: 11.5),
            ),
            value: _worksAlone!,
            onChanged: _busy || !_confirmBeforeAction
                ? null
                : (value) => _setSheetState(() { _worksAlone = value; _markOpsDirty(); }),
          ),
        if (_deploysAlone != null)
          SwitchListTile(
            key: const ValueKey('hubbot-deploys-alone-switch'),
            contentPadding: EdgeInsets.zero,
            title: Text(
              s.t('확인이 끝난 배포는 묻지 않기', 'Do not ask about checked deploys'),
              style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
            ),
            subtitle: Text(
              s.t(
                '시험, 검토, 백업이 끝났고 되돌릴 수 있는 배포는 묻지 않고 하고 결과만 브리핑에서 알려 드립니다. 빠진 것이 있으면 봇에게 돌려보냅니다. 돈, 삭제, 글 발행, 권한이 걸린 일은 계속 묻습니다.',
                'A deploy that was tested, reviewed and backed up, and that can be undone, goes ahead and you read the result in the briefing. If one of these is missing, it goes back to its bot. Money, deletion, publishing posts and permissions still ask.',
              ),
              style: const TextStyle(fontSize: 11.5),
            ),
            value: _deploysAlone!,
            onChanged: _busy
                ? null
                : (value) => _setSheetState(() { _deploysAlone = value; _markOpsDirty(); }),
          ),
        HubBotAskRulesSection(controller: _controller),
        SwitchListTile(
          key: const ValueKey('hubbot-auto-welcome-switch'),
          contentPadding: EdgeInsets.zero,
          title: Text(
            s.t('첫 진입 자동 환영', 'Auto welcome on first open'),
            style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
          ),
          subtitle: Text(
            s.t(
              '허브봇 방을 처음 열 때 선택지 안내를 자동으로 보여줍니다.',
              'Show onboarding choices automatically when the HubBot room opens.',
            ),
            style: const TextStyle(fontSize: 11.5),
          ),
          value: _autoWelcome,
          onChanged: _busy
              ? null
              : (value) => _setSheetState(() { _autoWelcome = value; _markOpsDirty(); }),
        ),
        const SizedBox(height: 8),
        SwitchListTile(
          key: const ValueKey('hubbot-proactive-watchdog-switch'),
          contentPadding: EdgeInsets.zero,
          title: Text(
            s.t('능동 멈춤·장애 감지', 'Proactive stall & failure watchdog'),
            style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
          ),
          subtitle: Text(
            s.t(
              '작업이 멈추거나 봇이 저하되면 허브봇이 먼저 점검합니다.',
              'HubBot checks in when tasks stall or bots degrade.',
            ),
            style: const TextStyle(fontSize: 11.5),
          ),
          value: _proactiveWatchdog,
          onChanged: _busy
              ? null
              : (value) => _setSheetState(() { _proactiveWatchdog = value; _markOpsDirty(); }),
        ),
        TextField(
          key: const ValueKey('hubbot-stall-threshold-field'),
          controller: _stallThresholdCtrl,
          enabled: !_busy,
          keyboardType: TextInputType.number,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) => _markOpsDirty(),
          decoration: InputDecoration(
            labelText: s.t('멈춤 감지 기준 (분)', 'Stall threshold (minutes)'),
            hintText: '15',
            helperText: s.t(
              '이 시간 동안 움직임이 없으면 멈춤으로 봅니다.',
              'Flag a task as stalled after this much inactivity.',
            ),
            isDense: true,
          ),
        ),
        // 16px breathing room so the stall-threshold helperText can never
        // collide with this field's floating label at 360dp / 1.3x text scale.
        const SizedBox(height: 16),
        TextField(
          key: const Key('hubbot-user-timezone-field'),
          controller: _userTimezoneCtrl,
          enabled: !_busy,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) => _setSheetState(_markOpsDirty),
          decoration: InputDecoration(
            labelText: s.t('사용자 시간대 (IANA Timezone)', 'User timezone (IANA)'),
            hintText: s.t(
              '자동 (${resolvedTimezone.isNotEmpty ? resolvedTimezone : '허브 기본'})',
              'Auto (${resolvedTimezone.isNotEmpty ? resolvedTimezone : 'hub default'})',
            ),
            helperText: s.t(
              '비워두면 허브/기기 기본 시간대를 사용합니다 (예: Asia/Seoul, America/New_York, UTC)',
              'Leave empty to use the hub/device default (e.g. Asia/Seoul, America/New_York, UTC)',
            ),
            isDense: true,
          ),
        ),
        const SizedBox(height: 6),
        Wrap(
          spacing: 6,
          runSpacing: 6,
          children: [
            for (final preset in _kTimezonePresets)
              ChoiceChip(
                key: ValueKey('hubbot-tz-preset-$preset'),
                label: Text(preset, style: const TextStyle(fontSize: 11.5)),
                selected: _selectedTimezonePreset == preset,
                visualDensity: VisualDensity.standard,
                materialTapTargetSize: MaterialTapTargetSize.padded,
                onSelected: _busy
                    ? null
                    : (_) {
                        _setSheetState(() {
                          _userTimezoneCtrl.text = preset == '자동' ? '' : preset;
                          _markOpsDirty();
                        });
                      },
              ),
          ],
        ),
        const SizedBox(height: 8),
        if (defaultGuidelines.isNotEmpty) ...[
          _buildDefaultGuidelinesCard(defaultGuidelines, s, cs, context),
          const SizedBox(height: 10),
        ],
        TextField(
          key: const ValueKey('hubbot-system-prompt-field'),
          controller: _systemPromptCtrl,
          enabled: !_busy,
          minLines: 3,
          maxLines: 6,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) => _markOpsDirty(),
          decoration: InputDecoration(
            labelText: s.t('사용자 지정 시스템 지시', 'Custom system instruction'),
            hintText: s.t(
              '허브봇이 항상 따를 말투·규칙을 적어 주세요.',
              'Describe tone and rules HubBot should always follow.',
            ),
            alignLabelWithHint: true,
            isDense: true,
          ),
        ),
        const SizedBox(height: 6),
        Text(
          s.t(
            '저장 후 새 메시지부터 바로 적용됩니다.',
            'Applies to new messages right after saving.',
          ),
          style: TextStyle(
            fontSize: 11,
            color: cs.onSurface.withValues(alpha: 0.62),
          ),
        ),
      ],
    );
  }
  /// Compact "Telegram 봇 연동" card inside the 운영 옵션 pane.
  ///
  /// Status badge (연결됨 (@username) / 미설정), enable switch, a 3-step
  /// @BotFather hint, password-obscured token field, allowed chat IDs field
  /// with a quick-add chip when the hub reports `last_seen_chat_id`, plus
  /// 연결 테스트 and 저장 buttons. Hidden on hubs without the
  /// `/hubbot/telegram/*` routes so older hubs keep the card unchanged.
  /// Everything wraps or ellipsizes so the card never overflows at
  /// 360x640 with 1.3x text scaling in both themes.
  Widget _buildTelegramCard(AppStrings s, ColorScheme cs, bool isDark) {
    final connected = _telegramEnabled &&
        (_telegramTokenHint.isNotEmpty || _telegramBotUsername.isNotEmpty);
    final badgeLabel = connected
        ? (_telegramBotUsername.isNotEmpty
              ? s.t('연결됨 ($_telegramBotUsername)', 'Connected ($_telegramBotUsername)')
              : s.t('연결됨', 'Connected'))
        : s.t('미설정', 'Not set');
    final badgeColor = connected
        ? (isDark ? AppColors.emerald : AppColors.emeraldLightText)
        : AppColors.amberTextFor(isDark ? Brightness.dark : Brightness.light);
    final busy = _telegramSaving || _telegramTesting;
    return Container(
      key: const ValueKey('hubbot-telegram-card'),
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: cs.surfaceContainerLowest,
        borderRadius: BorderRadius.circular(
          AppRadius.concentric(AppRadius.md, padding: 12),
        ),
        border: Border.all(
          color: cs.onSurface.withValues(alpha: 0.10),
          width: 0.8,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  s.t('Telegram 봇 연동', 'Telegram bot integration'),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 13.5,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              _statusChip(badgeLabel, badgeColor),
            ],
          ),
          const SizedBox(height: 4),
          Text(
            s.t(
              '허브봇 브리핑과 주의 알림을 텔레그램으로도 받습니다.',
              'Receive HubBot briefings and alerts on Telegram too.',
            ),
            style: TextStyle(
              fontSize: 11.5,
              height: 1.35,
              color: cs.onSurface.withValues(alpha: 0.66),
            ),
          ),
          const SizedBox(height: 8),
          Text(
            s.t(
              '@BotFather 3단계: 1) /newbot 으로 봇 생성 후 토큰 복사 '
              '2) 토큰 붙여넣고 저장 '
              '3) 봇에게 메시지를 보낸 뒤 감지된 채팅 ID 허용',
              '@BotFather 3 steps: 1) create a bot with /newbot and copy the '
              'token 2) paste and save it 3) message the bot, then allow the '
              'detected chat ID',
            ),
            key: const ValueKey('hubbot-telegram-guide'),
            style: TextStyle(
              fontSize: 11,
              height: 1.4,
              color: cs.onSurface.withValues(alpha: 0.60),
            ),
          ),
          SwitchListTile(
            key: const ValueKey('hubbot-telegram-enable-switch'),
            contentPadding: EdgeInsets.zero,
            dense: true,
            visualDensity: VisualDensity.compact,
            title: Text(
              s.t('텔레그램 알림 사용', 'Enable Telegram alerts'),
              style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600),
            ),
            subtitle: Text(
              s.t(
                '끄면 연결은 유지하고 알림 전송만 멈춥니다.',
                'Keeps the connection but stops notifications.',
              ),
              style: const TextStyle(fontSize: 11.5),
            ),
            value: _telegramEnabled,
            onChanged: busy
                ? null
                : (value) => _setSheetState(() => _telegramEnabled = value),
          ),
          TextField(
            key: const ValueKey('hubbot-telegram-token-field'),
            controller: _telegramTokenCtrl,
            enabled: !busy,
            obscureText: true,
            autocorrect: false,
            enableSuggestions: false,
            scrollPadding: const EdgeInsets.only(bottom: 72),
            decoration: InputDecoration(
              labelText: s.t('봇 토큰 (Bot Token)', 'Bot token'),
              hintText: _telegramTokenHint.isNotEmpty
                  ? s.t(
                      '저장됨 ($_telegramTokenHint) · 새 토큰 입력 시 교체',
                      'Saved ($_telegramTokenHint) · enter a new token to replace',
                    )
                  : '123456:ABC-DEF',
              helperText: s.t(
                '저장된 토큰은 다시 표시되지 않습니다.',
                'The saved token is never shown again.',
              ),
              isDense: true,
            ),
          ),
          const SizedBox(height: 8),
          TextField(
            key: const ValueKey('hubbot-telegram-chat-ids-field'),
            controller: _telegramChatIdsCtrl,
            enabled: !busy,
            autocorrect: false,
            enableSuggestions: false,
            scrollPadding: const EdgeInsets.only(bottom: 72),
            decoration: InputDecoration(
              labelText: s.t('허용 채팅 ID', 'Allowed chat IDs'),
              hintText: s.t('예: 123456789, 987654321', 'e.g. 123456789, 987654321'),
              helperText: s.t(
                '쉼표로 여러 채팅 ID를 구분합니다.',
                'Separate multiple chat IDs with commas.',
              ),
              isDense: true,
            ),
          ),
          if (_telegramLastSeenChatId.isNotEmpty) ...[
            const SizedBox(height: 8),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                ActionChip(
                  key: const ValueKey('hubbot-telegram-allow-last-chip'),
                  label: Text(
                    s.t(
                      '최근 감지된 채팅 허용 ($_telegramLastSeenChatId)',
                      'Allow last detected chat ($_telegramLastSeenChatId)',
                    ),
                    style: const TextStyle(fontSize: 11.5),
                  ),
                  onPressed: busy ? null : _allowLastSeenTelegramChat,
                ),
              ],
            ),
          ],
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              OutlinedButton.icon(
                key: const ValueKey('hubbot-telegram-test-btn'),
                style: OutlinedButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  tapTargetSize: MaterialTapTargetSize.padded,
                ),
                onPressed: busy ? null : _testTelegram,
                icon: _telegramTesting
                    ? const SizedBox(
                        width: 14,
                        height: 14,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.send_rounded, size: 17),
                label: Text(s.t('연결 테스트', 'Test connection')),
              ),
              FilledButton.icon(
                key: const ValueKey('hubbot-telegram-save-btn'),
                style: FilledButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  tapTargetSize: MaterialTapTargetSize.padded,
                ),
                onPressed: busy ? null : _saveTelegram,
                icon: const Icon(Icons.save_rounded, size: 17),
                label: Text(s.t('저장', 'Save')),
              ),
            ],
          ),
          if (_telegramFeedback != null &&
              _telegramFeedback!.trim().isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              _telegramFeedback!,
              key: const ValueKey('hubbot-telegram-feedback'),
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w600,
                color: _telegramFeedbackIsError
                    ? (isDark ? AppColors.rose : AppColors.roseLightText)
                    : (isDark
                          ? AppColors.primaryText
                          : AppColors.emeraldLightText),
              ),
            ),
          ],
        ],
      ),
    );
  }
  /// Compact, collapsible card listing the hub's public default guidelines.
  ///
  /// Shown only when `GET /hubbot/config` advertises `default_guidelines` so
  /// older hubs keep the 운영 옵션 card unchanged.
  Widget _buildDefaultGuidelinesCard(
    List<HubBotDefaultGuideline> guidelines,
    AppStrings s,
    ColorScheme cs,
    BuildContext context,
  ) {
    return Container(
      key: const ValueKey('hubbot-default-guidelines-card'),
      width: double.infinity,
      decoration: BoxDecoration(
        color: cs.surfaceContainerLowest,
        borderRadius: BorderRadius.circular(AppRadius.card),
        border: Border.all(
          color: cs.onSurface.withValues(alpha: 0.10),
          width: 0.8,
        ),
      ),
      child: Theme(
        data: Theme.of(context).copyWith(
          dividerColor: Colors.transparent,
        ),
        child: ExpansionTile(
          key: const ValueKey('hubbot-default-guidelines-tile'),
          tilePadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 2),
          childrenPadding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
          visualDensity: VisualDensity.compact,
          shape: const Border(),
          collapsedShape: const Border(),
          title: Text(
            s.t(
              '기본 탑재 운영 지침 (공용 · ${guidelines.length}개)',
              'Built-in guidelines (shared · ${guidelines.length})',
            ),
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w700,
              height: 1.25,
            ),
          ),
          subtitle: Padding(
            padding: const EdgeInsets.only(top: 2),
            child: Text(
              s.t(
                '허브가 기본으로 따르는 공용 규칙입니다.',
                'Shared rules the hub follows by default.',
              ),
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 11,
                height: 1.3,
                color: cs.onSurface.withValues(alpha: 0.62),
              ),
            ),
          ),
          children: [
            for (final guideline in guidelines)
              Padding(
                padding: const EdgeInsets.only(bottom: 8),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      guideline.label,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w600,
                        height: 1.3,
                      ),
                    ),
                    if (guideline.rule.trim().isNotEmpty &&
                        guideline.rule.trim() != guideline.label) ...[
                      const SizedBox(height: 2),
                      Text(
                        guideline.rule.trim(),
                        maxLines: 3,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 11,
                          height: 1.35,
                          color: cs.onSurface.withValues(alpha: 0.72),
                        ),
                      ),
                    ],
                    if (guideline.category.trim().isNotEmpty ||
                        guideline.tags.isNotEmpty) ...[
                      const SizedBox(height: 4),
                      Wrap(
                        spacing: 6,
                        runSpacing: 4,
                        children: [
                          if (guideline.category.trim().isNotEmpty)
                            _statusChip(
                              guideline.category.trim(),
                              AppColors.emerald,
                            ),
                          for (final tag in guideline.tags.take(3))
                            _statusChip(tag, AppColors.violet),
                        ],
                      ),
                    ],
                  ],
                ),
              ),
          ],
        ),
      ),
    );
  }

  Widget _sectionTitle(String text, ColorScheme cs) {
    return Text(
      text,
      style: TextStyle(
        fontSize: 12,
        fontWeight: FontWeight.w700,
        letterSpacing: -0.1,
        color: cs.onSurface.withValues(alpha: 0.78),
      ),
    );
  }

  /// Crisp saved/unsaved status row shown under an API key field so users
  /// always know whether a key is stored on the hub. "저장됨" is emerald,
  /// "미저장" is amber (AA in both themes via the AppColors text variants).
  Widget _buildKeyStatusRow({
    required Key key,
    required AppStrings s,
    required bool isDark,
    required bool saved,
    required String hint,
  }) {
    final color = saved
        ? (isDark ? AppColors.emerald : AppColors.emeraldLightText)
        : AppColors.amberTextFor(isDark ? Brightness.dark : Brightness.light);
    final label = saved
        ? (hint.trim().isEmpty
              ? s.t('키 저장됨 · 새 키 입력 시 교체', 'Key saved · enter a new key to replace')
              : s.t(
                  '키 저장됨 (${hint.trim()}) · 새 키 입력 시 교체',
                  'Key saved (${hint.trim()}) · enter a new key to replace',
                ))
        : s.t('키 미저장 · API 키를 입력하세요', 'Key not saved · enter an API key');
    return Text(
      key: key,
      label,
      style: TextStyle(
        fontSize: 11,
        fontWeight: FontWeight.w600,
        height: 1.35,
        color: color,
      ),
    );
  }

  Widget _statusChip(String label, Color color) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.16),
        borderRadius: BorderRadius.circular(AppRadius.pill),
        border: Border.all(color: color.withValues(alpha: 0.36)),
      ),
      child: Text(
        label,
        style: TextStyle(
          fontSize: 10.5,
          fontWeight: FontWeight.w700,
          color: color,
        ),
      ),
    );
  }
}
