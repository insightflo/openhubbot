part of '../hubbot_settings_sheet.dart';

extension _HubBotSettingsProviderDetailViewPart on _HubBotSettingsSheetState {
  /// Builds the `PUT /hubbot/config` payload for a CLI subscription provider.
  /// Never leaks another provider's stale `model` or `base_url` on switch.
  Map<String, dynamic> _cliProviderDetailBody(
    String normalized,
    Map<String, dynamic> body,
  ) {
    final model = _detailModelCtrl.text.trim();
    final currentPrimary = _normalizeProviderId(
      _controller.hubBotConfig.provider,
    );
    if (normalized == currentPrimary && model.isNotEmpty) {
      body['model'] = model;
    }
    return body;
  }

  /// Loads the active drill-down provider's fields. Guardrail 5: a saved
  /// custom endpoint (`saved_base_url`) wins over the catalog default so
  /// reopening a provider never wipes the user's URL.
  void _fillProviderDetailControllers(String id, HubBotConfig cfg) {
    final normalized = _normalizeProviderId(id);
    if (normalized == 'web-search' || normalized == 'decision') return;
    final fallback = hubBotFallbackProvider(normalized);
    HubBotProviderSpec? serverSpec;
    for (final spec in cfg.providers) {
      if (hubBotProviderDisplayKey(spec.id) ==
          hubBotProviderDisplayKey(normalized)) {
        serverSpec = spec;
        break;
      }
    }
    final spec = serverSpec ?? fallback;
    final isPrimary =
        hubBotProviderDisplayKey(cfg.provider) ==
        hubBotProviderDisplayKey(normalized);
    final savedBase = spec?.savedBaseUrl.trim() ?? '';
    final defaultBase = spec?.defaultBaseUrl.trim() ?? '';
    final catalogBase = spec?.baseUrl.trim() ?? '';
    final cfgBase = isPrimary ? cfg.baseUrl.trim() : '';
    _baseUrlCtrl.text = savedBase.isNotEmpty
        ? savedBase
        : (cfgBase.isNotEmpty
              ? cfgBase
              : (defaultBase.isNotEmpty ? defaultBase : catalogBase));

    final savedModel = spec?.savedModel.trim() ?? '';
    final cfgModel = isPrimary ? cfg.model.trim() : '';
    final defaultModel = spec?.defaultModel.trim() ?? '';
    _detailModelCtrl.text = savedModel.isNotEmpty
        ? savedModel
        : (cfgModel.isNotEmpty ? cfgModel : defaultModel);

    _apiKeyCtrl.clear();
    _oauthTokenCtrl.clear();
    _gatewayTokenCtrl.clear();
    _oauthRefreshUrlCtrl.text = isPrimary ? cfg.oauthRefreshUrl : '';
  }

  void _openProviderDetail(String id) {
    if (_busy) return;
    FocusManager.instance.primaryFocus?.unfocus();
    final normalized = _normalizeProviderId(id);
    _fillProviderDetailControllers(normalized, _controller.hubBotConfig);
    // The local OpenCodex gateway only works with an endpoint + model, so an
    // empty draft opens prefilled with the documented defaults. Non-empty
    // saved values (Guardrail 5) are never overwritten.
    if (normalized == 'ocx-proxy') {
      _applyOcxProxyDefaults();
      if (_detailModelCtrl.text.trim().isEmpty) {
        _detailModelCtrl.text = _kOcxProxyDefaultModel;
      }
    }
    _setSheetState(() {
      _tab = 'providers';
      _detailProviderId = normalized;
      _detailDraftProviderId = normalized;
      _expandedProvider = normalized;
    });
    final s = AppStrings.of(context, _controller);
    final flowRunning = _flow?.isPending == true && _flowProviderId == normalized;
    if (_isCliSubscription(normalized) &&
        !flowRunning &&
        !_busy &&
        _connectionOf(normalized, s).status != 'connected') {
      unawaited(_startAuth(normalized));
    } else if (flowRunning) {
      _revealAfterFrame(_providerPanelKey);
    }
  }

  Future<void> _saveProviderCredentialAndLoadModels(String id) async {
    final s = AppStrings.of(context, _controller);
    final normalized = _normalizeProviderId(id);
    _setSheetState(() {
      _saving = true;
      _feedback = null;
    });
    try {
      final cfg = await _controller.saveHubBotProviderCredential(
        hubBotWireProviderId(normalized),
        apiKey: _apiKeyCtrl.text.trim(),
        baseUrl: _baseUrlCtrl.text.trim(),
      );
      if (!mounted) return;
      _setSheetState(() {
        _savedCredentialProviders.add(normalized);
        _dirtyScopes.remove('providerDetail:$id');
        _apiKeyCtrl.clear();
        if (cfg.providers.isNotEmpty ||
            cfg.configured ||
            cfg.provider.trim().isNotEmpty) {
          _applyConfig(cfg);
        }
      });
      _setFeedback(
        s.t(
          '키를 저장하고 모델 목록을 불러옵니다.',
          'Saved the key and loading models.',
        ),
      );
    } catch (e) {
      if (!mounted) return;
      _setFeedback(e.toString(), isError: true);
    } finally {
      if (mounted) _setSheetState(() => _saving = false);
    }
  }

  Future<void> _deleteProviderCredential(String id) async {
    final s = AppStrings.of(context, _controller);
    final normalized = _normalizeProviderId(id);
    _setSheetState(() {
      _saving = true;
      _feedback = null;
    });
    try {
      final cfg = await _controller.deleteHubBotProviderCredential(
        hubBotWireProviderId(normalized),
      );
      if (!mounted) return;
      _setSheetState(() {
        _savedCredentialProviders.remove(normalized);
        _dirtyScopes.remove('providerDetail:$id');
        _apiKeyCtrl.clear();
        if (cfg.providers.isNotEmpty ||
            cfg.configured ||
            cfg.provider.trim().isNotEmpty) {
          _applyConfig(cfg);
        }
      });
      _setFeedback(
        s.t('저장된 키를 삭제했습니다.', 'Deleted the saved key.'),
      );
    } catch (e) {
      if (!mounted) return;
      _setFeedback(e.toString(), isError: true);
    } finally {
      if (mounted) _setSheetState(() => _saving = false);
    }
  }

  /// Decision detail save payload. Vault-mapped providers never resend
  /// credential fields, and only a provider switch sends `inherit`.
  Map<String, dynamic> _decisionUpdateBody() {
    final cfg = _controller.hubBotConfig;
    final provider = _effectiveDecisionProvider();
    final previous = cfg.decisionProvider.trim().isEmpty
        ? 'none'
        : cfg.decisionProvider.trim();
    final providerChanged = provider != previous || previous == 'none';
    final mapped = _decisionVaultProviderFor(provider) != null;
    final body = <String, dynamic>{
      'decision_mode': _decisionMode,
      'decision_enabled': _decisionMode != 'off',
      'decision_provider': provider,
      'decision_model': _decisionModelCtrl.text.trim(),
      'decision_confidence_threshold': _decisionConfidenceThreshold,
    };
    if (!mapped) {
      body['decision_base_url'] = _decisionBaseUrlCtrl.text.trim();
      final decisionKey = _decisionApiKeyCtrl.text.trim();
      if (decisionKey.isNotEmpty) body['decision_api_key'] = decisionKey;
    }
    if (providerChanged) {
      body['decision_credential_mode'] = 'inherit';
    } else if (cfg.decisionCredentialMode != null) {
      body['decision_credential_mode'] = cfg.decisionCredentialMode;
    }
    return body;
  }

  /// One-step drill-down inside the 제공자 tab: top bar + back button + the
  /// provider's own form / panel. System back returns to the list via PopScope.
  Widget _buildProviderDetailView(
    String id,
    AppStrings s,
    ColorScheme cs,
    bool isDark,
  ) {
    final normalized = _normalizeProviderId(id);
    final isWebSearch = normalized == 'web-search';
    final isDecision = normalized == 'decision';
    String label;
    String hint = '';
    String status = 'disconnected';
    if (isWebSearch) {
      label = s.t(
        '웹 검색 (Firecrawl / Tavily)',
        'Web search (Firecrawl / Tavily)',
      );
      final cfg = _controller.hubBotConfig;
      status = (cfg.hasFirecrawlApiKey || cfg.hasTavilyApiKey)
          ? 'connected'
          : 'disconnected';
    } else if (isDecision) {
      label = s.t('빠른 판단(디시전) 모델', 'Fast decision model');
      final cfg = _controller.hubBotConfig;
      status = cfg.decisionMode != 'off' ? 'connected' : 'disconnected';
    } else {
      final spec = _apiProviderSpec(normalized);
      final authMatch = _authProviderOptions.where(
        (entry) =>
            hubBotProviderDisplayKey(entry.id) ==
            hubBotProviderDisplayKey(normalized),
      );
      label = authMatch.isNotEmpty
          ? authMatch.first.label
          : (spec.id == normalized ? spec.displayLabel : normalized);
      final connection = _connectionOf(normalized, s);
      status = connection.status;
      hint = connection.hint;
    }
    final connected = status == 'connected';
    final accent = isDark ? AppColors.primaryText : AppColors.lightTeal;
    final Widget body;
    if (isWebSearch) {
      body = _buildWebSearchCard(s, cs, isDark);
    } else if (isDecision) {
      body = _buildDecisionCard(s, cs, context);
    } else {
      final isApiKey = _isApiKeyProvider(normalized);
      final keySaved = isApiKey && _providerKeySaved(normalized, s);
      final spec = _apiProviderSpec(normalized);
      if (isApiKey && !keySaved) {
        body = Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            _buildProviderPanel(normalized, s, cs, isDark),
            const SizedBox(height: 10),
            FilledButton.icon(
              key: const ValueKey('hubbot-provider-save-key-btn'),
              style: FilledButton.styleFrom(
                minimumSize: const Size(48, 48),
                tapTargetSize: MaterialTapTargetSize.padded,
              ),
              onPressed: _busy
                  ? null
                  : () => _saveProviderCredentialAndLoadModels(normalized),
              icon: const Icon(Icons.key_rounded, size: 17),
              label: Text(
                s.t('키 저장 · 모델 불러오기', 'Save key · load models'),
              ),
            ),
          ],
        );
      } else if (isApiKey) {
        body = Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            _buildProviderPanel(normalized, s, cs, isDark),
            const SizedBox(height: 10),
            ModelPickerField(
              fieldKey: const ValueKey('hubbot-model-field'),
              controller: _detailModelCtrl,
              hubController: _controller,
              providerId: normalized,
              slot: 'primary',
              labelText: s.t('모델', 'Model'),
              hintText: spec.defaultModel,
              enabled: !_busy,
              onChanged: (_) => _markDetailDirty(normalized),
            ),
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                FilledButton.icon(
                  key: const ValueKey('hubbot-provider-apply-btn'),
                  style: FilledButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    tapTargetSize: MaterialTapTargetSize.padded,
                  ),
                  onPressed: _busy
                      ? null
                      : () => _saveProviderDetail(normalized),
                  icon: const Icon(Icons.check_rounded, size: 17),
                  label: Text(s.t('기본 모델로 적용', 'Apply as primary')),
                ),
                OutlinedButton.icon(
                  key: const ValueKey('hubbot-provider-delete-key-btn'),
                  style: OutlinedButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    tapTargetSize: MaterialTapTargetSize.padded,
                  ),
                  onPressed: _busy
                      ? null
                      : () => _deleteProviderCredential(normalized),
                  icon: const Icon(Icons.delete_outline_rounded, size: 17),
                  label: Text(s.t('저장된 키 삭제', 'Delete saved key')),
                ),
              ],
            ),
          ],
        );
      } else {
        body = Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            _buildProviderPanel(normalized, s, cs, isDark),
            if (normalized == 'ocx-proxy' ||
                normalized == 'oauth-bearer') ...[
              const SizedBox(height: 10),
              ModelPickerField(
                fieldKey: const ValueKey('hubbot-model-field'),
                controller: _detailModelCtrl,
                hubController: _controller,
                providerId: normalized,
                slot: 'primary',
                labelText: s.t('모델', 'Model'),
                hintText: spec.defaultModel,
                enabled: !_busy,
                onChanged: (_) => _markDetailDirty(normalized),
              ),
            ],
          ],
        );
      }
    }

    final statusBadge = Container(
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
        connected
            ? s.t('연결됨', 'Connected')
            : s.t('미연결', 'Not connected'),
        style: TextStyle(
          fontSize: 10.5,
          fontWeight: FontWeight.w700,
          color: connected ? accent : cs.onSurface.withValues(alpha: 0.64),
        ),
      ),
    );
    // Keep the badge on its own line at large text scales where the back
    // button, provider icon and title already fill most of a 360dp row.
    final stackHeaderBadge =
        MediaQuery.textScalerOf(context).scale(1) > 1.15 ||
        MediaQuery.sizeOf(context).width < 360;

    return Column(
      key: const ValueKey('hubbot-provider-detail'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            TextButton.icon(
              key: const ValueKey('hubbot-provider-back'),
              style: TextButton.styleFrom(
                minimumSize: const Size(48, 48),
                tapTargetSize: MaterialTapTargetSize.padded,
                padding: const EdgeInsets.symmetric(horizontal: 6),
              ),
              onPressed: _busy
                  ? null
                  : () => _setSheetState(() {
                      _detailProviderId = null;
                      _detailDraftProviderId = null;
                      _expandedProvider = null;
                    }),
              icon: const Icon(Icons.arrow_back_rounded, size: 17),
              label: Text(
                s.t('제공자', 'Providers'),
                overflow: TextOverflow.ellipsis,
              ),
            ),
            const SizedBox(width: 4),
            HubBotProviderIcon(providerId: normalized, size: 22, color: accent),
            const SizedBox(width: 8),
            Expanded(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    label,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 14,
                      fontWeight: FontWeight.w700,
                      height: 1.25,
                    ),
                  ),
                  if (hint.isNotEmpty)
                    Text(
                      hint,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: _noteStyle(cs),
                    ),
                ],
              ),
            ),
            if (!stackHeaderBadge) ...[
              const SizedBox(width: 6),
              statusBadge,
            ],
          ],
        ),
        if (stackHeaderBadge) ...[
          const SizedBox(height: 6),
          statusBadge,
        ],
        const SizedBox(height: 8),
        body,
      ],
    );
  }
  /// Web search fragment of the save body. A clear flag only ships while the
  /// hub actually holds that key.
  Map<String, dynamic> _webSearchUpdateBody() {
    final cfg = _controller.hubBotConfig;
    return cfg.toWebSearchUpdateJson(
      provider: _webSearchProvider,
      firecrawlApiKey: _firecrawlApiKeyCtrl.text,
      clearFirecrawlApiKey: cfg.hasFirecrawlApiKey && _clearFirecrawlKey,
      tavilyApiKey: _tavilyApiKeyCtrl.text,
      clearTavilyApiKey: cfg.hasTavilyApiKey && _clearTavilyKey,
    );
  }

  /// Compact "웹 검색 (Firecrawl / Tavily)" card inside the 운영 옵션 pane:
  /// default provider chips, one obscured key field per provider with the
  /// masked saved hint and a clear toggle, plus a one-line failover caption.
  Widget _buildWebSearchCard(AppStrings s, ColorScheme cs, bool isDark) {
    final cfg = _controller.hubBotConfig;
    final accent = isDark ? AppColors.teal : AppColors.lightTeal;
    final labelAccent = isDark ? AppColors.primaryText : AppColors.lightTeal;
    return Container(
      key: const ValueKey('hubbot-web-search-card'),
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: _cardDecoration(cs),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _cardTitle(s.t('웹 검색 (Firecrawl / Tavily)', 'Web Search (Firecrawl / Tavily)'), cs),
          const SizedBox(height: 2),
          Text(
            s.t(
              '두 키를 모두 등록하면 기본 검색 실패 시 자동으로 다른 검색으로 전환됩니다.',
              'With both keys saved, a failed default search switches to the other one automatically.',
            ),
            key: const ValueKey('hubbot-web-search-helper'),
            style: _noteStyle(cs),
          ),
          const SizedBox(height: 10),
          Wrap(
            key: const ValueKey('hubbot-web-search-provider-selector'),
            spacing: 6,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              for (final provider in kHubBotWebSearchProviders)
                ChoiceChip(
                  key: ValueKey('hubbot-web-search-provider-chip-$provider'),
                  label: Text(
                    provider == 'tavily'
                        ? 'Tavily'
                        : s.t('Firecrawl (기본)', 'Firecrawl (default)'),
                    style: TextStyle(
                      fontSize: 12,
                      fontWeight: _webSearchProvider == provider
                          ? FontWeight.w700
                          : FontWeight.w600,
                      color: _webSearchProvider == provider
                          ? labelAccent
                          : null,
                    ),
                  ),
                  selected: _webSearchProvider == provider,
                  selectedColor: AppColors.teal.withValues(
                    alpha: isDark ? 0.18 : 0.12,
                  ),
                  side: BorderSide(
                    color: _webSearchProvider == provider
                        ? accent
                        : cs.onSurface.withValues(alpha: 0.14),
                    width: _webSearchProvider == provider ? 1.2 : 0.8,
                  ),
                  showCheckmark: false,
                  materialTapTargetSize: MaterialTapTargetSize.padded,
                  onSelected: _busy
                      ? null
                      : (_) => _setSheetState(() {
                          _webSearchProvider = provider;
                          _markDetailDirty('web-search');
                        }),
                ),
            ],
          ),
          const SizedBox(height: 8),
          ..._buildWebSearchKeyFields(
            s: s,
            isDark: isDark,
            id: 'firecrawl',
            label: 'Firecrawl API Key',
            controller: _firecrawlApiKeyCtrl,
            saved: cfg.hasFirecrawlApiKey,
            hint: cfg.firecrawlApiKeyHint.trim(),
            clear: _clearFirecrawlKey,
            onClear: (value) => _setSheetState(() { _clearFirecrawlKey = value; _markDetailDirty('web-search'); }),
          ),
          const SizedBox(height: 8),
          ..._buildWebSearchKeyFields(
            s: s,
            isDark: isDark,
            id: 'tavily',
            label: 'Tavily API Key',
            controller: _tavilyApiKeyCtrl,
            saved: cfg.hasTavilyApiKey,
            hint: cfg.tavilyApiKeyHint.trim(),
            clear: _clearTavilyKey,
            onClear: (value) => _setSheetState(() { _clearTavilyKey = value; _markDetailDirty('web-search'); }),
          ),
        ],
      ),
    );
  }

  /// One obscured key field plus, when the hub holds that key, the masked
  /// status row and a `저장된 키 삭제` toggle.
  List<Widget> _buildWebSearchKeyFields({
    required AppStrings s,
    required bool isDark,
    required String id,
    required String label,
    required TextEditingController controller,
    required bool saved,
    required String hint,
    required bool clear,
    required ValueChanged<bool> onClear,
  }) {
    return [
      TextField(
        key: ValueKey('hubbot-web-search-$id-key-field'),
        controller: controller,
        enabled: !_busy,
        obscureText: true,
        autocorrect: false,
        enableSuggestions: false,
        scrollPadding: const EdgeInsets.only(bottom: 72),
        onChanged: (_) => _markDetailDirty('web-search'),
        decoration: InputDecoration(
          labelText: label,
          hintText: saved
              ? (hint.isNotEmpty
                    ? s.t('저장됨: $hint', 'Saved: $hint')
                    : s.t('비우면 기존 키 유지', 'Leave empty to keep the key'))
              : s.t('새 API 키 입력', 'Enter a new API key'),
          isDense: true,
        ),
      ),
      if (saved) ...[
        const SizedBox(height: 6),
        _buildKeyStatusRow(
          key: ValueKey('hubbot-web-search-$id-key-status'),
          s: s,
          isDark: isDark,
          saved: true,
          hint: hint,
        ),
        CheckboxListTile(
          key: ValueKey('hubbot-web-search-$id-key-clear'),
          contentPadding: EdgeInsets.zero,
          dense: true,
          visualDensity: VisualDensity.compact,
          controlAffinity: ListTileControlAffinity.leading,
          title: Text(
            s.t('저장된 키 삭제', 'Delete the saved key'),
            style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600),
          ),
          value: clear,
          onChanged: _busy ? null : (value) => onClear(value == true),
        ),
      ],
    ];
  }
  /// Compact "빠른 판단(디시전) 모델 (선택)" card inside the 운영 옵션 pane.
  ///
  /// Zero-chrome: the 3-stage mode selector always shows, the provider form only
  /// reveals when the mode is `shadow`/`on`, and observed telemetry appears only
  /// once the hub reports calls. Everything uses [Wrap]/`isExpanded` so the card
  /// never overflows at `360x640` with `1.3x` text scaling.
  Widget _buildDecisionCard(
    AppStrings s,
    ColorScheme cs,
    BuildContext context,
  ) {
    final options = _decisionProviderOptions;
    final providerId = _safeDecisionProvider(options);
    final spec = _decisionProviderSpec(providerId);
    final decisionKeyHint = _controller.hubBotConfig.decisionApiKeyHint.trim();
    final hasDecisionKey =
        _controller.hubBotConfig.hasDecisionApiKey ||
        decisionKeyHint.isNotEmpty;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final modeHint = switch (_decisionMode) {
      'shadow' => s.t(
        '관찰: 응답 변경 없이 속도·절감만 측정',
        'Shadow: measure latency and savings without changing replies',
      ),
      'on' => s.t(
        '적용: 빠른 분류로 즉시 응답·토큰 절약',
        'On: fast classification for instant replies and token savings',
      ),
      _ => s.t(
        '끄기: 허브봇은 지금처럼 기본 응답만 사용합니다.',
        'Off: HubBot keeps using the standard reply path only.',
      ),
    };
    return Container(
      key: const ValueKey('hubbot-decision-card'),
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
            s.t(
              '빠른 판단(디시전) 모델 (선택)',
              'Fast decision model (optional)',
            ),
            style: const TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w700,
              height: 1.25,
            ),
          ),
          const SizedBox(height: 2),
          Text(
            modeHint,
            style: TextStyle(
              fontSize: 11,
              height: 1.35,
              color: cs.onSurface.withValues(alpha: 0.68),
            ),
          ),
          const SizedBox(height: 8),
          Wrap(
            key: const ValueKey('hubbot-decision-mode-selector'),
            spacing: 6,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              for (final mode in <({String id, String label})>[
                (id: 'off', label: s.t('끄기', 'Off')),
                (id: 'shadow', label: s.t('관찰', 'Shadow')),
                (id: 'on', label: s.t('적용', 'On')),
              ])
                ChoiceChip(
                  key: ValueKey('hubbot-decision-mode-${mode.id}'),
                  label: Text(mode.label),
                  selected: _decisionMode == mode.id,
                  visualDensity: VisualDensity.compact,
                  materialTapTargetSize: MaterialTapTargetSize.padded,
                  onSelected: _busy
                      ? null
                      : (_) => _setSheetState(() {
                          _decisionMode = mode.id;
                          _markDetailDirty('decision');
                        }),
                ),
            ],
          ),
          if (!_decisionStats.isEmpty) ...[
            const SizedBox(height: 8),
            _buildDecisionStatsBanner(s, cs),
          ],
          if (_showOpenCodeDecisionGuide) ...[
            const SizedBox(height: 8),
            _buildOpenCodeDecisionRow(s, cs),
          ],
          if (_decisionMode != 'off') ...[
            const SizedBox(height: 10),
            DropdownButtonFormField<String>(
              key: const ValueKey('hubbot-decision-provider-dropdown'),
              initialValue: providerId,
              isExpanded: true,
              decoration: InputDecoration(
                labelText: s.t('빠른 판단 모델', 'Decision model provider'),
                isDense: true,
              ),
              items: [
                for (final option in options)
                  DropdownMenuItem<String>(
                    value: option.id,
                    child: Text(
                      option.displayLabel,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
              ],
              onChanged: _busy
                  ? null
                  : (value) {
                      if (value == null) return;
                      _onDecisionProviderChanged(value);
                    },
            ),
            const SizedBox(height: 4),
            Text(
              spec.capabilityNote,
              key: const ValueKey('hubbot-decision-provider-note'),
              style: TextStyle(
                fontSize: 11,
                color: cs.onSurface.withValues(alpha: 0.62),
              ),
            ),
            const SizedBox(height: 8),
            ModelPickerField(
              fieldKey: const ValueKey('hubbot-decision-model-field'),
              controller: _decisionModelCtrl,
              hubController: _controller,
              providerId: providerId,
              slot: 'decision',
              labelText: s.t('모델', 'Model'),
              hintText: spec.defaultModel.trim().isEmpty
                  ? 'typesafe/jev-1.14'
                  : spec.defaultModel,
              enabled: !_busy,
              onChanged: (_) => _markDetailDirty('decision'),
            ),
            const SizedBox(height: 8),
            if (_decisionVaultProviderFor(providerId) != null)
              Text(
                s.t(
                  '제공자 탭에 저장된 인증·주소를 자동 사용합니다.',
                  'Uses the credential and endpoint saved in the provider tab.',
                ),
                key: const ValueKey('hubbot-decision-vault-helper'),
                style: _noteStyle(cs),
              )
            else ...[
              TextField(
                key: const ValueKey('hubbot-decision-base-url-field'),
                controller: _decisionBaseUrlCtrl,
                enabled: !_busy,
                keyboardType: TextInputType.url,
                scrollPadding: const EdgeInsets.only(bottom: 72),
                onChanged: (_) => _markDetailDirty('decision'),
                decoration: InputDecoration(
                  labelText: s.t('Base URL (선택)', 'Base URL (optional)'),
                  hintText: spec.defaultBaseUrl.trim().isEmpty
                      ? 'https://api.openai.com/v1'
                      : spec.defaultBaseUrl,
                  isDense: true,
                ),
              ),
              if (spec.requiresApiKey) ...[
                const SizedBox(height: 8),
                TextField(
                  key: const ValueKey('hubbot-decision-api-key-field'),
                  controller: _decisionApiKeyCtrl,
                  enabled: !_busy,
                  obscureText: true,
                  autocorrect: false,
                  enableSuggestions: false,
                  scrollPadding: const EdgeInsets.only(bottom: 72),
                  onChanged: (_) => _markDetailDirty('decision'),
                  decoration: InputDecoration(
                    labelText: s.t('디시전 API 키', 'Decision API key'),
                    // "비우면 기존 키 유지" is only truthful when a key is saved.
                    hintText: hasDecisionKey
                        ? (decisionKeyHint.isNotEmpty
                              ? s.t(
                                  '저장됨: $decisionKeyHint',
                                  'Saved: $decisionKeyHint',
                                )
                              : s.t('비우면 기존 키 유지', 'Leave empty to keep the key'))
                        : s.t('새 API 키 입력', 'Enter a new API key'),
                    isDense: true,
                  ),
                ),
                const SizedBox(height: 6),
                _buildKeyStatusRow(
                  key: const ValueKey('hubbot-decision-api-key-status'),
                  s: s,
                  isDark: isDark,
                  saved: hasDecisionKey,
                  hint: decisionKeyHint,
                ),
              ],
            ],
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                OutlinedButton.icon(
                  key: const ValueKey('hubbot-decision-test-btn'),
                  style: OutlinedButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    tapTargetSize: MaterialTapTargetSize.padded,
                  ),
                  onPressed: _busy || _testingDecision ? null : _testDecision,
                  icon: const Icon(Icons.bolt_rounded, size: 17),
                  label: Text(s.t('디시전 테스트', 'Test decision')),
                ),
              ],
            ),
            if (_isLocalDecisionProvider(providerId)) ...[
              const SizedBox(height: 10),
              _buildLocalDecisionCard(s, cs, providerId),
            ],
          ],
        ],
      ),
    );
  }
  /// Compact observed-stats banner (`decision_stats`).
  Widget _buildDecisionStatsBanner(AppStrings s, ColorScheme cs) {
    final stats = _decisionStats;
    return Container(
      key: const ValueKey('hubbot-decision-stats-banner'),
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      decoration: BoxDecoration(
        color: cs.onSurface.withValues(alpha: 0.04),
        borderRadius: BorderRadius.circular(AppRadius.sm),
        border: Border.all(color: cs.onSurface.withValues(alpha: 0.10)),
      ),
      child: Wrap(
        spacing: 6,
        runSpacing: 4,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          _statusChip(
            s.t('호출 ${stats.totalCalls}', 'Calls ${stats.totalCalls}'),
            AppColors.violet,
          ),
          _statusChip(
            s.t(
              '즉시 응답 ${stats.fastPathHits}',
              'Fast-path ${stats.fastPathHits}',
            ),
            AppColors.emerald,
          ),
          if (stats.avgLatencyMs > 0)
            _statusChip(
              s.t(
                '평균 ${stats.avgLatencyMs}ms',
                'Avg ${stats.avgLatencyMs}ms',
              ),
              AppColors.teal,
            ),
          if (stats.estimatedTokensSaved > 0)
            _statusChip(
              s.t(
                '절감 토큰 ~${stats.estimatedTokensSaved}',
                '~${stats.estimatedTokensSaved} tokens saved',
              ),
              AppColors.amber,
            ),
        ],
      ),
    );
  }

  /// Local System-1 model card (`local-ollaya` / `local-ollama`) with the
  /// mandatory approval-gated install flow.
  Widget _buildLocalDecisionCard(
    AppStrings s,
    ColorScheme cs,
    String providerId,
  ) {
    _scheduleLocalStatusLoad(providerId);
    final runtimeName = providerId == 'local-ollaya' ? 'Ollaya' : 'Ollama';
    final status = _localStatus;
    // A probe result only applies to the provider it was requested for.
    final matches = status.available && _localStatusProvider == providerId;
    final models = matches
        ? status.models
        : fallbackHubBotLocalDecisionModels(providerId);
    final installed = matches ? status.installedModels : const <String>[];
    final statusLabel = !matches
        ? (_loadingLocal
              ? s.t('$runtimeName 확인 중…', 'Checking $runtimeName…')
              : s.t('$runtimeName 확인 필요', '$runtimeName not checked'))
        : status.runtimeRunning
        ? s.t('$runtimeName 실행 중', '$runtimeName running')
        : status.runtimeInstalled
        ? s.t(
            '$runtimeName 설치됨 · 실행 안 됨',
            '$runtimeName installed · not running',
          )
        : s.t('$runtimeName 미설치 · 확인 필요', '$runtimeName not detected');
    return Container(
      key: const ValueKey('hubbot-decision-local-card'),
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: cs.onSurface.withValues(alpha: 0.03),
        // Concentric: outer = inner (AppRadius.md install action) + padding + border.
        borderRadius: BorderRadius.circular(
          AppRadius.concentric(AppRadius.md, padding: 10),
        ),
        border: Border.all(color: cs.onSurface.withValues(alpha: 0.10)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            s.t('로컬 $runtimeName 모델', 'Local $runtimeName models'),
            style: const TextStyle(
              fontSize: 12.5,
              fontWeight: FontWeight.w700,
              height: 1.25,
            ),
          ),
          const SizedBox(height: 2),
          Text(
            statusLabel,
            key: const ValueKey('hubbot-decision-local-status'),
            style: TextStyle(
              fontSize: 11,
              height: 1.3,
              color: cs.onSurface.withValues(alpha: 0.64),
            ),
          ),
          if (_loadingLocal) ...[
            const SizedBox(height: 6),
            const LinearProgressIndicator(minHeight: 2),
          ],
          const SizedBox(height: 4),
          for (final model in models)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.center,
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          model.displayLabel,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                        Text(
                          model.sizeHint.trim().isEmpty
                              ? model.id
                              : '${model.id} · ${model.sizeHint}',
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: 10.5,
                            height: 1.3,
                            color: cs.onSurface.withValues(alpha: 0.6),
                          ),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(width: 6),
                  if (model.installed || installed.contains(model.id))
                    _statusChip(s.t('설치됨', 'Installed'), AppColors.emerald)
                  else
                    TextButton(
                      key: ValueKey('hubbot-decision-install-${model.id}'),
                      style: TextButton.styleFrom(
                        minimumSize: const Size(48, 48),
                        tapTargetSize: MaterialTapTargetSize.padded,
                      ),
                      onPressed: _busy || _installingLocal
                          ? null
                          : () => _confirmInstallLocalModel(model, providerId),
                      child: _installingLocal && _installingModelId == model.id
                          ? const SizedBox(
                              width: 14,
                              height: 14,
                              child: CircularProgressIndicator(strokeWidth: 2),
                            )
                          : Text(s.t('설치', 'Install')),
                    ),
                ],
              ),
            ),
          if (status.activeInstallMessage.trim().isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              status.activeInstallMessage.trim(),
              key: const ValueKey('hubbot-decision-local-install-message'),
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 10.5,
                height: 1.3,
                color: cs.onSurface.withValues(alpha: 0.64),
              ),
            ),
          ],
        ],
      ),
    );
  }
}
