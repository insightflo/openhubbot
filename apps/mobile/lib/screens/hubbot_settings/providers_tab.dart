part of '../hubbot_settings_sheet.dart';

extension _HubBotSettingsProvidersPart on _HubBotSettingsSheetState {
  /// Master list of every provider on the 제공자 tab, grouped into the 5
  /// web-parity sections and filtered by the search field.
  Widget _buildProvidersTab(AppStrings s, ColorScheme cs, bool isDark) {
    final query = _providerSearchCtrl.text.trim().toLowerCase();
    bool matches(({String id, String label, String status, String hint}) row) {
      if (query.isEmpty) return true;
      return row.id.toLowerCase().contains(query) ||
          row.label.toLowerCase().contains(query) ||
          row.hint.toLowerCase().contains(query);
    }

    final options = _primaryProviderOptions;
    final rows = <({String id, String label, String status, String hint})>[];
    final seenIds = <String>{};
    for (final option in options) {
      final connection = _connectionOf(option.id, s);
      rows.add((
        id: option.id,
        label: option.label,
        status: connection.status,
        hint: connection.hint,
      ));
      seenIds.add(option.id);
    }

    // Guardrail 4: a stored or unknown provider id must stay visible and
    // selectable even when the hub catalog does not advertise it.
    final stored = _normalizeProviderId(_controller.hubBotConfig.provider);
    if (stored.isNotEmpty &&
        stored != 'none' &&
        !seenIds.any(
          (id) => hubBotProviderDisplayKey(id) == hubBotProviderDisplayKey(stored),
        )) {
      final spec = hubBotFallbackProvider(stored);
      rows.insert(
        0,
        (
          id: stored,
          label: spec?.displayLabel ?? stored,
          status: 'connected',
          hint: s.t('저장된 제공자', 'Saved provider'),
        ),
      );
      seenIds.add(stored);
    }

    final connectedRows = rows
        .where((row) => row.status == 'connected')
        .where(matches)
        .toList(growable: false);
    final allConnectedIds = rows
        .where((row) => row.status == 'connected')
        .map((row) => row.id)
        .toSet();

    final authIds = _authProviderOptions.map((entry) => entry.id).toSet();
    final subscriptionRows = rows
        .where((row) => !allConnectedIds.contains(row.id))
        .where((row) => authIds.contains(row.id))
        .where(matches)
        .toList(growable: false);
    final apiRows = rows
        .where((row) => !allConnectedIds.contains(row.id))
        .where(
          (row) =>
              _isApiKeyProvider(row.id) ||
              (!authIds.contains(row.id) &&
                  !kHubBotCliSubscriptionIds.contains(row.id)),
        )
        .where(matches)
        .toList(growable: false);

    final cfg = _controller.hubBotConfig;
    final webRow = (
      id: 'web-search',
      label: s.t('웹 검색 (Firecrawl / Tavily)', 'Web search (Firecrawl / Tavily)'),
      status: (cfg.hasFirecrawlApiKey || cfg.hasTavilyApiKey)
          ? 'connected'
          : 'disconnected',
      hint: normalizeHubBotWebSearchProvider(cfg.webSearchProvider) == 'tavily'
          ? 'Tavily'
          : 'Firecrawl',
    );
    final decisionRow = (
      id: 'decision',
      label: s.t('빠른 판단(디시전) 모델', 'Fast decision model'),
      status: (cfg.decisionMode.trim().isNotEmpty &&
              cfg.decisionMode.trim() != 'off')
          ? 'connected'
          : 'disconnected',
      hint: cfg.decisionMode == 'off'
          ? s.t('꺼짐', 'Off')
          : cfg.decisionMode,
    );

    final sectionWidgets = <Widget>[];
    void addSection(String title, String id, List<({String id, String label, String status, String hint})> items) {
      if (items.isEmpty) return;
      sectionWidgets.add(
        Padding(
          padding: EdgeInsets.only(top: sectionWidgets.isEmpty ? 0 : 12),
          child: Column(
            key: ValueKey('hubbot-providers-section-$id'),
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              _providerGroupLabel(title, items.length, cs),
              const SizedBox(height: 2),
              for (final row in items) _buildProviderRow(row, s, cs, isDark),
            ],
          ),
        ),
      );
    }

    addSection(s.t('연결됨', 'Connected'), 'connected', connectedRows);
    addSection(s.t('구독 인증', 'Subscription auth'), 'subscription', subscriptionRows);
    addSection(s.t('API 제공자', 'API providers'), 'api', apiRows);
    if (matches(webRow)) {
      addSection(s.t('웹 검색', 'Web search'), 'websearch', [webRow]);
    }
    if (matches(decisionRow)) {
      addSection(
        s.t('빠른 판단(디시전) 모델', 'Fast decision model'),
        'decision',
        [decisionRow],
      );
    }

    return Column(
      key: const ValueKey('hubbot-providers-tab'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        TextField(
          key: const ValueKey('hubbot-provider-search'),
          controller: _providerSearchCtrl,
          enabled: !_busy,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) => _setSheetState(() {}),
          decoration: InputDecoration(
            labelText: s.t('제공자 검색', 'Search providers'),
            prefixIcon: const Icon(Icons.search_rounded, size: 18),
            isDense: true,
          ),
        ),
        const SizedBox(height: 8),
        if (sectionWidgets.isEmpty)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 16),
            child: Text(
              s.t('검색 결과가 없습니다.', 'No providers match your search.'),
              key: const ValueKey('hubbot-providers-empty'),
              style: _noteStyle(cs),
            ),
          )
        else
          ...sectionWidgets,
      ],
    );
  }

  Widget _providerGroupLabel(String label, int count, ColorScheme cs) {
    final style = TextStyle(
      fontSize: 12,
      fontWeight: FontWeight.w700,
      letterSpacing: -0.1,
      color: cs.onSurface.withValues(alpha: 0.78),
    );
    return Row(
      children: [
        Text(label, style: style),
        const SizedBox(width: 6),
        Text(
          '$count',
          style: style.copyWith(
            color: cs.onSurface.withValues(alpha: 0.62),
            fontFeatures: const [FontFeature.tabularFigures()],
          ),
        ),
      ],
    );
  }

  /// One provider row: icon, name, masked hint and a status pill. Tapping it
  /// drills down into its detail view (one step deeper inside the 제공자 tab).
  Widget _buildProviderRow(
    ({String id, String label, String status, String hint}) row,
    AppStrings s,
    ColorScheme cs,
    bool isDark,
  ) {
    final connected = row.status == 'connected';
    final statusLabel = connected
        ? s.t('연결됨', 'Connected')
        : s.t('미연결', 'Not connected');
    final statusColor = connected
        ? (isDark ? AppColors.primaryText : AppColors.lightTeal)
        : cs.onSurface.withValues(alpha: 0.64);
    return Padding(
      padding: const EdgeInsets.only(top: 6),
      child: Material(
        color: Colors.transparent,
        child: InkWell(
          key: ValueKey('hubbot-provider-row-${row.id}'),
          borderRadius: BorderRadius.circular(
            AppRadius.concentric(AppRadius.sm, padding: 10),
          ),
          onTap: _busy ? null : () => _openProviderDetail(row.id),
          child: ConstrainedBox(
            constraints: const BoxConstraints(minHeight: 48),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
              child: Row(
                children: [
                  HubBotProviderIcon(
                    providerId: row.id,
                    size: 22,
                    color: isDark ? AppColors.primaryText : AppColors.lightTeal,
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          row.label,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: 13,
                            fontWeight: FontWeight.w600,
                            height: 1.25,
                          ),
                        ),
                        if (row.hint.isNotEmpty)
                          Text(
                            row.hint,
                            key: ValueKey('hubbot-provider-hint-${row.id}'),
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 11,
                              color: cs.onSurface.withValues(alpha: 0.62),
                            ),
                          ),
                      ],
                    ),
                  ),
                  const SizedBox(width: 8),
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                    decoration: BoxDecoration(
                      color: connected
                          ? AppColors.teal.withValues(alpha: isDark ? 0.18 : 0.12)
                          : cs.onSurface.withValues(alpha: 0.06),
                      borderRadius: BorderRadius.circular(AppRadius.pill),
                      border: Border.all(
                        color: connected
                            ? (isDark ? AppColors.teal : AppColors.lightTeal)
                            : cs.onSurface.withValues(alpha: 0.14),
                        width: 0.8,
                      ),
                    ),
                    child: Text(
                      statusLabel,
                      key: ValueKey('hubbot-provider-status-${row.id}'),
                      style: TextStyle(
                        fontSize: 10.5,
                        fontWeight: FontWeight.w700,
                        color: statusColor,
                      ),
                    ),
                  ),
                  const SizedBox(width: 2),
                  Icon(
                    Icons.chevron_right_rounded,
                    size: 18,
                    color: cs.onSurface.withValues(alpha: 0.50),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  /// Inline login / credential panel for [id]: a CLI subscription login
  /// (device or paste code), the local OpenCodex gateway, a direct OAuth
  /// token, or an API key + base URL.
  Widget _buildProviderPanel(
    String id,
    AppStrings s,
    ColorScheme cs,
    bool isDark,
  ) {
    final savedProvider = _normalizeProviderId(_controller.hubBotConfig.provider);
    final cli = _isCliSubscription(id);
    final Widget panel;
    if (id == 'ocx-proxy') {
      panel = _buildOcxProxyForm(s, cs);
    } else if (id == 'oauth-bearer') {
      panel = _buildOauthBearerForm(s, cs);
    } else if (cli) {
      panel = _buildCliLoginPanel(id, s, cs, isDark);
    } else {
      panel = _buildApiKeyPanel(id, s, cs, isDark);
    }
    return Column(
      key: ValueKey('hubbot-provider-panel-$id'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (savedProvider != id) ...[
          Text(
            cli
                ? s.t(
                    '로그인을 마치면 이 제공자가 주 모델로 전환됩니다.',
                    'Finishing sign-in makes this provider the primary model.',
                  )
                : _isApiKeyProvider(id) && !_providerKeySaved(id, s)
                ? s.t(
                    '키를 저장하면 이 제공자의 모델 목록을 불러옵니다.',
                    'Saving the key loads this provider model list.',
                  )
                : s.t(
                    '저장하면 이 제공자가 주 모델로 연결됩니다.',
                    'Saving makes this provider the primary model.',
                  ),
            key: const ValueKey('hubbot-provider-primary-note'),
            style: _noteStyle(cs),
          ),
          const SizedBox(height: 8),
        ],
        panel,
      ],
    );
  }

  /// CLI subscription login: status copy, a login / re-login button, and the
  /// device / paste-code flow card once this provider's login is running.
  Widget _buildCliLoginPanel(
    String id,
    AppStrings s,
    ColorScheme cs,
    bool isDark,
  ) {
    final connected = _connectionOf(id, s).status == 'connected';
    final flow = _flow;
    final showFlow = flow != null && _flowProviderId == id;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          connected
              ? s.t(
                  '구독 로그인이 연결되어 있습니다. 다시 로그인하면 계정을 바꿀 수 있습니다.',
                  'The subscription is signed in. Sign in again to switch accounts.',
                )
              : s.t(
                  '구독 계정으로 로그인하면 API 키 없이 사용할 수 있습니다.',
                  'Sign in with your subscription to use it without an API key.',
                ),
          style: _noteStyle(cs),
        ),
        const SizedBox(height: 8),
        FilledButton.tonalIcon(
          key: ValueKey('hubbot-provider-login-$id'),
          style: FilledButton.styleFrom(
            minimumSize: const Size(48, 48),
            tapTargetSize: MaterialTapTargetSize.padded,
          ),
          onPressed: _busy ? null : () => _startAuth(id),
          icon: const Icon(Icons.login_rounded, size: 17),
          label: Text(
            connected ? s.t('다시 로그인', 'Sign in again') : s.t('로그인 시작', 'Start sign-in'),
          ),
        ),
        if (showFlow) ...[
          const SizedBox(height: 10),
          _buildAuthFlowCard(flow, s, cs, isDark),
        ],
      ],
    );
  }

  /// API-key provider panel: base URL + write-only API key with the saved /
  /// not-saved status, plus the OpenCode free-start guide for OpenCode.
  Widget _buildApiKeyPanel(
    String id,
    AppStrings s,
    ColorScheme cs,
    bool isDark,
  ) {
    // Saved status is provider-scoped: vault credentials saved from this
    // sheet, the primary key, or hub-reported connection status.
    final apiKeyHint = _providerKeyHint(id);
    final hasApiKey = _providerKeySaved(id, s);
    final spec = _apiProviderSpec(id);
    return Column(
      key: const ValueKey('hubbot-api-key-panel'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (id == _kOpenCodeProviderId) ...[
          _buildOpenCodeGuideCard(s, cs),
          const SizedBox(height: 10),
        ],
        TextField(
          key: const ValueKey('hubbot-base-url-field'),
          controller: _baseUrlCtrl,
          enabled: !_busy,
          keyboardType: TextInputType.url,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) => _markDetailDirty(id),
          decoration: InputDecoration(
            labelText: spec.requiresBaseUrl
                ? 'Base URL'
                : s.t('Base URL (선택)', 'Base URL (optional)'),
            hintText: spec.baseUrl.trim().isEmpty
                ? 'https://api.openai.com/v1'
                : spec.baseUrl,
            isDense: true,
          ),
        ),
        const SizedBox(height: 10),
        TextField(
          key: const ValueKey('hubbot-api-key-field'),
          controller: _apiKeyCtrl,
          enabled: !_busy,
          obscureText: true,
          autocorrect: false,
          enableSuggestions: false,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) => _markDetailDirty(id),
          decoration: InputDecoration(
            labelText: s.t('API 키', 'API key'),
            // "비우면 기존 키 유지" is only truthful when a key is actually saved.
            hintText: hasApiKey
                ? (apiKeyHint.isNotEmpty
                      ? s.t('저장됨: $apiKeyHint', 'Saved: $apiKeyHint')
                      : s.t('비우면 기존 키 유지', 'Leave empty to keep the key'))
                : s.t('새 API 키 입력', 'Enter a new API key'),
            isDense: true,
          ),
        ),
        const SizedBox(height: 6),
        _buildKeyStatusRow(
          key: const ValueKey('hubbot-api-key-status'),
          s: s,
          isDark: isDark,
          saved: hasApiKey,
          hint: apiKeyHint,
        ),
      ],
    );
  }

  /// Local OpenCodex gateway panel (base URL + optional bearer token). The
  /// model lives in the 주 모델 card.
  Widget _buildOcxProxyForm(AppStrings s, ColorScheme cs) {
    return Column(
      key: const ValueKey('hubbot-ocx-proxy-form'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          s.t(
            '로컬 OpenCodex 게이트웨이 주소를 지정합니다. 구독 인증은 게이트웨이가 대신 처리합니다.',
            'Point HubBot at your local OpenCodex gateway; it handles subscription auth.',
          ),
          style: TextStyle(
            fontSize: 11.5,
            height: 1.35,
            color: cs.onSurface.withValues(alpha: 0.72),
          ),
        ),
        const SizedBox(height: 8),
        TextField(
          key: const ValueKey('hubbot-ocx-proxy-base-url-field'),
          controller: _baseUrlCtrl,
          enabled: !_busy,
          keyboardType: TextInputType.url,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) => _markDetailDirty(_detailProviderId ?? ''),
          decoration: InputDecoration(
            labelText: s.t('게이트웨이 Base URL', 'Gateway base URL'),
            hintText: _kOcxProxyDefaultBaseUrl,
            isDense: true,
          ),
        ),
        const SizedBox(height: 8),
        TextField(
          key: const ValueKey('hubbot-ocx-proxy-token-field'),
          controller: _gatewayTokenCtrl,
          enabled: !_busy,
          obscureText: true,
          autocorrect: false,
          enableSuggestions: false,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) => _markDetailDirty(_detailProviderId ?? ''),
          decoration: InputDecoration(
            labelText: s.t('Bearer 토큰 (선택)', 'Bearer token (optional)'),
            hintText: 'ocx-...',
            isDense: true,
          ),
        ),
        const SizedBox(height: 6),
        Text(
          s.t(
            '토큰을 비워 저장하면 게이트웨이의 기존 인증을 그대로 사용합니다.',
            'Leave the token empty to reuse the gateway\'s existing auth.',
          ),
          style: TextStyle(
            fontSize: 11,
            color: cs.onSurface.withValues(alpha: 0.62),
          ),
        ),
      ],
    );
  }

  /// Direct OAuth token panel (token, refresh URL, base URL). The model lives
  /// in the 주 모델 card.
  Widget _buildOauthBearerForm(AppStrings s, ColorScheme cs) {
    return Column(
      key: const ValueKey('hubbot-oauth-bearer-form'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          s.t(
            'OAuth 액세스 토큰과 갱신 주소를 직접 저장합니다.',
            'Store an OAuth access token and refresh URL directly.',
          ),
          style: TextStyle(
            fontSize: 11.5,
            height: 1.35,
            color: cs.onSurface.withValues(alpha: 0.72),
          ),
        ),
        const SizedBox(height: 8),
        TextField(
          key: const ValueKey('hubbot-oauth-token-field'),
          controller: _oauthTokenCtrl,
          enabled: !_busy,
          obscureText: true,
          autocorrect: false,
          enableSuggestions: false,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) => _markDetailDirty(_detailProviderId ?? ''),
          decoration: InputDecoration(
            labelText: s.t('OAuth 액세스 토큰', 'OAuth access token'),
            hintText: _controller.hubBotConfig.oauthTokenHint
                    .trim()
                    .isNotEmpty
                ? s.t(
                    '저장됨: ${_controller.hubBotConfig.oauthTokenHint}',
                    'Saved: ${_controller.hubBotConfig.oauthTokenHint}',
                  )
                : 'ya29...',
            isDense: true,
          ),
        ),
        const SizedBox(height: 8),
        TextField(
          key: const ValueKey('hubbot-oauth-refresh-url-field'),
          controller: _oauthRefreshUrlCtrl,
          enabled: !_busy,
          keyboardType: TextInputType.url,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) => _markDetailDirty(_detailProviderId ?? ''),
          decoration: InputDecoration(
            labelText: s.t(
              'OAuth 갱신 주소 (선택)',
              'OAuth refresh URL (optional)',
            ),
            hintText: 'https://oauth2.googleapis.com/token',
            isDense: true,
          ),
        ),
        const SizedBox(height: 8),
        TextField(
          key: const ValueKey('hubbot-oauth-base-url-field'),
          controller: _baseUrlCtrl,
          enabled: !_busy,
          keyboardType: TextInputType.url,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) => _markDetailDirty(_detailProviderId ?? ''),
          decoration: InputDecoration(
            labelText: s.t('Base URL (선택)', 'Base URL (optional)'),
            hintText: 'https://api.openai.com/v1',
            isDense: true,
          ),
        ),
        const SizedBox(height: 6),
        Text(
          s.t(
            '토큰을 비워 저장하면 기존 토큰을 유지합니다.',
            'Leave the token empty to keep the existing token.',
          ),
          style: TextStyle(
            fontSize: 11,
            color: cs.onSurface.withValues(alpha: 0.62),
          ),
        ),
      ],
    );
  }

  /// Device-code / paste-code login card: status chips, the verification URL
  /// and user code with open / copy actions, the paste-code field, and the
  /// cancel / sign-out actions.
  Widget _buildAuthFlowCard(
    HubBotAuthFlow flow,
    AppStrings s,
    ColorScheme cs,
    bool isDark,
  ) {
    final accent = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final message = flow.message.trim();
    final error = flow.error.trim();
    final showMessage = message.isNotEmpty && message != error;
    final messageColor = flow.failed
        ? (isDark ? AppColors.rose : AppColors.roseLightText)
        : flow.authorized
        ? (isDark ? AppColors.emerald : AppColors.lightTeal)
        : cs.onSurface.withValues(alpha: 0.78);
    return KeyedSubtree(
      key: _providerPanelKey,
      child: Container(
        key: const ValueKey('hubbot-auth-flow-card'),
        width: double.infinity,
        padding: const EdgeInsets.all(10),
        decoration: BoxDecoration(
          color: accent.withValues(alpha: isDark ? 0.12 : 0.08),
          // Concentric: wraps AppRadius.md buttons/pills at 10dp inset.
          borderRadius: BorderRadius.circular(
            AppRadius.concentric(AppRadius.md, padding: 10),
          ),
          border: Border.all(color: accent.withValues(alpha: 0.34)),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                _statusChip(
                  flow.authorized
                      ? s.t('인증 완료', 'Authorized')
                      : flow.failed
                      ? s.t('인증 실패', 'Failed')
                      : s.t('인증 대기', 'Waiting'),
                  flow.authorized
                      ? AppColors.emerald
                      : flow.failed
                      ? AppColors.rose
                      : AppColors.amber,
                ),
                if (flow.provider.trim().isNotEmpty)
                  _statusChip(flow.provider, AppColors.violet),
              ],
            ),
            if (flow.verificationUrl.trim().isNotEmpty) ...[
              const SizedBox(height: 8),
              Text(
                s.t('아래 주소를 브라우저에서 여세요', 'Open this URL in your browser'),
                style: const TextStyle(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(height: 2),
              SelectableText(
                flow.verificationUrl,
                key: const ValueKey('hubbot-auth-url'),
                style: TextStyle(
                  fontSize: 12,
                  color: isDark
                      ? AppColors.primaryText
                      : AppColors.chatUnreadLight,
                ),
              ),
              const SizedBox(height: 6),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  OutlinedButton.icon(
                    key: const ValueKey('hubbot-open-auth-url-btn'),
                    style: OutlinedButton.styleFrom(
                      minimumSize: const Size(48, 48),
                      tapTargetSize: MaterialTapTargetSize.padded,
                    ),
                    onPressed: () => _openUrl(flow.verificationUrl),
                    icon: const Icon(Icons.open_in_new_rounded, size: 16),
                    label: Text(s.t('주소 열기', 'Open URL')),
                  ),
                  OutlinedButton.icon(
                    key: const ValueKey('hubbot-copy-auth-url-btn'),
                    style: OutlinedButton.styleFrom(
                      minimumSize: const Size(48, 48),
                      tapTargetSize: MaterialTapTargetSize.padded,
                    ),
                    onPressed: () => _copy(
                      flow.verificationUrl,
                      s.t('인증 주소', 'authorization URL'),
                    ),
                    icon: const Icon(Icons.copy_rounded, size: 16),
                    label: Text(s.t('주소 복사', 'Copy URL')),
                  ),
                ],
              ),
            ],
            if (flow.userCode.trim().isNotEmpty) ...[
              const SizedBox(height: 8),
              Text(
                s.t('일회용 코드', 'One-time code'),
                style: const TextStyle(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(height: 2),
              Row(
                children: [
                  Expanded(
                    child: SelectableText(
                      flow.userCode,
                      key: const ValueKey('hubbot-auth-user-code'),
                      style: const TextStyle(
                        fontSize: 16,
                        fontWeight: FontWeight.w800,
                        letterSpacing: 1.4,
                      ),
                    ),
                  ),
                  IconButton(
                    key: const ValueKey('hubbot-copy-user-code-btn'),
                    tooltip: s.t('코드 복사', 'Copy code'),
                    constraints: const BoxConstraints(
                      minWidth: 48,
                      minHeight: 48,
                    ),
                    onPressed: () => _copy(
                      flow.userCode,
                      s.t('일회용 코드', 'one-time code'),
                    ),
                    icon: const Icon(Icons.copy_rounded, size: 18),
                  ),
                ],
              ),
            ],
            if (flow.needsCodeInput && !flow.authorized) ...[
              const SizedBox(height: 8),
              TextField(
                key: const ValueKey('hubbot-auth-code-field'),
                controller: _codeCtrl,
                enabled: !_busy,
                textInputAction: TextInputAction.done,
                scrollPadding: const EdgeInsets.only(bottom: 72),
                onSubmitted: (_) => _submitCode(),
                decoration: InputDecoration(
                  labelText: s.t('인증 코드 붙여넣기', 'Paste authorization code'),
                  hintText: s.t('브라우저에 표시된 코드', 'Code shown in browser'),
                  isDense: true,
                ),
              ),
              const SizedBox(height: 6),
              FilledButton.icon(
                key: const ValueKey('hubbot-submit-code-btn'),
                style: FilledButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  tapTargetSize: MaterialTapTargetSize.padded,
                ),
                onPressed: _polling ? null : _submitCode,
                icon: const Icon(Icons.check_rounded, size: 17),
                label: Text(s.t('코드 확인', 'Submit code')),
              ),
            ],
            if (showMessage) ...[
              const SizedBox(height: 6),
              Text(
                message,
                key: const ValueKey('hubbot-auth-message'),
                style: TextStyle(
                  fontSize: 11.5,
                  height: 1.35,
                  color: messageColor,
                ),
              ),
            ],
            if (error.isNotEmpty) ...[
              const SizedBox(height: 6),
              Text(
                error,
                key: const ValueKey('hubbot-auth-error'),
                style: TextStyle(
                  fontSize: 11.5,
                  color: isDark ? AppColors.rose : AppColors.roseLightText,
                ),
              ),
            ],
            const SizedBox(height: 6),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                TextButton.icon(
                  key: const ValueKey('hubbot-cancel-auth-btn'),
                  style: TextButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    tapTargetSize: MaterialTapTargetSize.padded,
                  ),
                  onPressed: _busy ? null : _cancelAuth,
                  icon: const Icon(Icons.close_rounded, size: 16),
                  label: Text(s.t('인증 취소', 'Cancel')),
                ),
                TextButton.icon(
                  key: const ValueKey('hubbot-signout-btn'),
                  style: TextButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    tapTargetSize: MaterialTapTargetSize.padded,
                  ),
                  onPressed: _busy ? null : _signOut,
                  icon: const Icon(Icons.logout_rounded, size: 16),
                  label: Text(s.t('로그아웃', 'Sign out')),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildSettingsScrollView({
    required EdgeInsets padding,
    required Widget child,
  }) {
    return Scrollbar(
      controller: _scrollCtrl,
      thumbVisibility: true,
      child: SingleChildScrollView(
        key: const ValueKey('hubbot-settings-scroll'),
        controller: _scrollCtrl,
        keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
        padding: padding,
        child: child,
      ),
    );
  }

  /// OpenCode 가입 / 로그인 연계 안내 카드: explains the free defaults
  /// (`deepseek-v4.1-flash-free` LLM, `jev-1.13-free` decision) and links out
  /// to https://opencode.ai/auth for signup / login + API key linking.
  Widget _buildOpenCodeGuideCard(AppStrings s, ColorScheme cs) {
    return Container(
      key: const ValueKey('hubbot-opencode-guide-card'),
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: cs.surfaceContainerLowest,
        // Concentric: wraps AppRadius.md inputs/controls at a 12dp inset.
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
          Text(
            s.t('OpenCode Zen (무료)', 'OpenCode Zen (free)'),
            key: const ValueKey('hubbot-opencode-guide-title'),
            style: const TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w700,
              height: 1.25,
            ),
          ),
          const SizedBox(height: 2),
          Text(
            s.t(
              'OpenCode에 가입·로그인한 뒤 API 키를 붙여넣어 연결하거나, 키 없이 무료 기본 모델로 바로 시작할 수 있습니다. 무료 기본값: LLM deepseek-v4.1-flash-free · 빠른 판단 jev-1.13-free.',
              'Sign up or sign in to OpenCode and paste an API key, or start right away with the free models. Free defaults: LLM deepseek-v4.1-flash-free · decision jev-1.13-free.',
            ),
            key: const ValueKey('hubbot-opencode-guide-note'),
            style: TextStyle(
              fontSize: 11.5,
              height: 1.35,
              color: cs.onSurface.withValues(alpha: 0.72),
            ),
          ),
          const SizedBox(height: 8),
          Wrap(
            key: const ValueKey('hubbot-opencode-guide-actions'),
            spacing: 8,
            runSpacing: 8,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              OutlinedButton.icon(
                key: const ValueKey('hubbot-opencode-auth-btn'),
                style: OutlinedButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  tapTargetSize: MaterialTapTargetSize.padded,
                ),
                onPressed: _busy
                    ? null
                    : () => _openUrl(_kOpenCodeAuthUrl),
                icon: const Icon(Icons.open_in_new_rounded, size: 17),
                label: Text(
                  s.t('OpenCode 가입 / 로그인 열기', 'Open OpenCode sign up / sign in'),
                  overflow: TextOverflow.ellipsis,
                ),
              ),
              FilledButton.icon(
                key: const ValueKey('hubbot-opencode-apply-btn'),
                style: FilledButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  tapTargetSize: MaterialTapTargetSize.padded,
                ),
                onPressed: _busy ? null : _applyOpenCodeDefaults,
                icon: const Icon(Icons.bolt_rounded, size: 17),
                label: Text(s.t('무료 기본값 사용', 'Use free defaults')),
              ),
            ],
          ),
        ],
      ),
    );
  }

  /// Compact OpenCode row inside the decision card: free `jev-1.13-free`
  /// decision default, signup link and the same 1-click apply.
  Widget _buildOpenCodeDecisionRow(AppStrings s, ColorScheme cs) {
    return Container(
      key: const ValueKey('hubbot-opencode-decision-row'),
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: cs.onSurface.withValues(alpha: 0.04),
        borderRadius: BorderRadius.circular(
          AppRadius.concentric(AppRadius.sm, padding: 10),
        ),
        border: Border.all(color: cs.onSurface.withValues(alpha: 0.12)),
      ),
      child: Wrap(
        spacing: 8,
        runSpacing: 6,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          Text(
            s.t(
              'OpenCode 무료 디시전 jev-1.13-free · 키 없이 바로 시작, 가입 후 API 키 연결 가능.',
              'OpenCode free decision jev-1.13-free · start keyless, or link an API key after signing up.',
            ),
            key: const ValueKey('hubbot-opencode-decision-note'),
            style: TextStyle(
              fontSize: 11,
              height: 1.35,
              color: cs.onSurface.withValues(alpha: 0.68),
            ),
          ),
          OutlinedButton.icon(
            key: const ValueKey('hubbot-opencode-decision-auth-btn'),
            style: OutlinedButton.styleFrom(
              minimumSize: const Size(48, 48),
              tapTargetSize: MaterialTapTargetSize.padded,
            ),
            onPressed: _busy
                ? null
                : () => _openUrl(_kOpenCodeAuthUrl),
            icon: const Icon(Icons.open_in_new_rounded, size: 17),
            label: Text(
              s.t('가입 / 로그인', 'Sign up / sign in'),
              overflow: TextOverflow.ellipsis,
            ),
          ),
          FilledButton.tonalIcon(
            key: const ValueKey('hubbot-opencode-decision-apply-btn'),
            style: FilledButton.styleFrom(
              minimumSize: const Size(48, 48),
              tapTargetSize: MaterialTapTargetSize.padded,
            ),
            onPressed: _busy
                ? null
                : () => _applyOpenCodeDefaults(llm: false),
            icon: const Icon(Icons.bolt_rounded, size: 17),
            label: Text(
              s.t('무료 기본값 사용', 'Use free defaults'),
              overflow: TextOverflow.ellipsis,
            ),
          ),
        ],
      ),
    );
  }
}
