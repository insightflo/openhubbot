import 'dart:async';

import 'package:flutter/material.dart';

import '../../l10n/app_strings.dart';
import '../../models/hub_models.dart';
import '../../state/hub_controller.dart';
import '../../theme/app_theme.dart';

/// Single-control model picker shared by every HubBot model slot.
///
/// When the provider model list is available the picker shows ONLY the
/// `목록에서 선택` dropdown (pinning any saved custom model so Flutter's
/// dropdown assertion can never fire) plus a refresh action and a `직접 입력`
/// toggle. In manual mode - or when the list is empty - it shows ONLY the
/// editable [TextField] (keeping [fieldKey] stable) plus refresh, and a
/// `목록에서 선택` back-toggle whenever a list exists. Toggling never wipes the
/// current controller value.
class ModelPickerField extends StatefulWidget {
  const ModelPickerField({
    super.key,
    required this.fieldKey,
    required this.controller,
    required this.hubController,
    required this.providerId,
    required this.labelText,
    this.slot,
    this.hintText,
    this.enabled = true,
    this.onChanged,
    this.onModelsLoaded,
    this.isDense = true,
  });

  final Key fieldKey;
  final TextEditingController controller;
  final HubController hubController;
  final String providerId;
  final String? slot;
  final String labelText;
  final String? hintText;
  final bool enabled;
  final ValueChanged<String>? onChanged;

  /// Notifies the owner of the freshly fetched provider model list (including
  /// additive per-model `reasoning_levels`) so reasoning chips can resolve the
  /// exact model-aware levels immediately.
  final void Function(String providerId, List<HubBotProviderModelOption> models)?
  onModelsLoaded;
  final bool isDense;

  @override
  State<ModelPickerField> createState() => _ModelPickerFieldState();
}

class _ModelPickerFieldState extends State<ModelPickerField> {
  HubBotProviderModelsResponse? _response;
  bool _loading = false;
  bool _manualMode = false;
  int _requestSeq = 0;

  String get _provider => widget.providerId.trim();
  String get _keySuffix =>
      (widget.slot?.trim().isNotEmpty == true ? widget.slot!.trim() : _provider);

  @override
  void initState() {
    super.initState();
    unawaited(_loadModels());
  }

  @override
  void didUpdateWidget(covariant ModelPickerField oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.providerId.trim() != widget.providerId.trim() ||
        oldWidget.slot != widget.slot) {
      // Never show the previous provider's list while the new one loads.
      _response = null;
      unawaited(_loadModels());
    }
  }

  Future<void> _loadModels({bool refresh = false}) async {
    final seq = ++_requestSeq;
    if (!mounted) return;
    setState(() => _loading = true);
    HubBotProviderModelsResponse result;
    try {
      result = await widget.hubController.fetchHubBotProviderModels(
        _provider,
        slot: widget.slot,
        refresh: refresh,
      );
    } catch (e) {
      result = HubBotProviderModelsResponse.catalog(
        provider: _provider,
        liveError: e.toString(),
      );
    }
    if (!mounted || seq != _requestSeq) return;
    setState(() {
      _response = result;
      _loading = false;
    });
    widget.onModelsLoaded?.call(_provider, result.models);
  }

  void _selectModel(String value) {
    widget.controller.text = value;
    widget.controller.selection = TextSelection.collapsed(offset: value.length);
    widget.onChanged?.call(value);
    setState(() {});
  }

  Widget _refreshButton(AppStrings s, String tooltip) {
    return IconButton(
      key: ValueKey('hubbot-model-refresh-$_keySuffix'),
      tooltip: tooltip,
      constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
      onPressed: widget.enabled && !_loading
          ? () => unawaited(_loadModels(refresh: true))
          : null,
      icon: _loading
          ? const SizedBox(
              width: 16,
              height: 16,
              child: CircularProgressIndicator(strokeWidth: 2),
            )
          : const Icon(Icons.refresh_rounded, size: 19),
    );
  }

  Widget _captionAndToggle(
    BuildContext context, {
    required String caption,
    required String toggleLabel,
  }) {
    final cs = Theme.of(context).colorScheme;
    return Wrap(
      spacing: 8,
      runSpacing: 2,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            if (_loading) ...[
              const SizedBox(
                width: 10,
                height: 10,
                child: CircularProgressIndicator(strokeWidth: 1.6),
              ),
              const SizedBox(width: 5),
            ],
            ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 190),
              child: Text(
                caption,
                key: ValueKey('hubbot-model-caption-$_keySuffix'),
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 10.5,
                  height: 1.3,
                  color: cs.onSurface.withValues(alpha: 0.64),
                ),
              ),
            ),
          ],
        ),
        TextButton(
          key: ValueKey('hubbot-model-picker-toggle-$_keySuffix'),
          style: TextButton.styleFrom(
            minimumSize: const Size(48, 48),
            tapTargetSize: MaterialTapTargetSize.padded,
            padding: const EdgeInsets.symmetric(horizontal: 8),
            visualDensity: VisualDensity.compact,
            foregroundColor: Theme.of(context).brightness == Brightness.dark
                ? AppColors.primaryText
                : AppColors.lightTeal,
          ),
          onPressed: widget.enabled
              ? () => setState(() => _manualMode = !_manualMode)
              : null,
          child: Text(toggleLabel),
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.hubController);
    final models = _response?.models ?? const <HubBotProviderModelOption>[];
    final hasList = models.isNotEmpty;
    final showDropdown = hasList && !_manualMode;
    final current = widget.controller.text.trim();
    final caption = _loading
        ? s.t('모델 목록 불러오는 중', 'Loading model list')
        : s.t('제공자 목록 ${models.length}개', 'Provider list: ${models.length}');
    final refreshTooltip = s.t('모델 목록 새로고침', 'Refresh model list');
    final toggleLabel = _manualMode
        ? s.t('목록에서 선택', 'Pick from list')
        : s.t('직접 입력', 'Type manually');

    final entries = <HubBotProviderModelOption>[];
    final seenIds = <String>{};
    for (final model in models) {
      final id = model.id.trim();
      if (id.isEmpty || !seenIds.add(id)) continue;
      entries.add(model);
    }
    // Pin a custom saved model so DropdownButtonFormField always has a
    // matching item and never trips the "exactly one item" assertion.
    if (current.isNotEmpty && seenIds.add(current)) {
      entries.add(HubBotProviderModelOption(id: current, label: current));
    }

    if (showDropdown) {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.center,
            children: [
              Expanded(
                child: KeyedSubtree(
                  key: ValueKey('hubbot-model-picker-$_keySuffix-$current'),
                  child: DropdownButtonFormField<String>(
                    key: ValueKey(
                      'hubbot-model-picker-dropdown-$_keySuffix',
                    ),
                    initialValue: entries.any((m) => m.id == current)
                        ? current
                        : null,
                    isExpanded: true,
                    decoration: InputDecoration(
                      labelText: s.t('목록에서 선택', 'Pick from list'),
                      isDense: true,
                    ),
                    items: [
                      for (final model in entries)
                        DropdownMenuItem<String>(
                          value: model.id,
                          child: Text(
                            model.displayLabel,
                            overflow: TextOverflow.ellipsis,
                          ),
                        ),
                    ],
                    onChanged: widget.enabled
                        ? (value) {
                            if (value == null) return;
                            _selectModel(value);
                          }
                        : null,
                  ),
                ),
              ),
              const SizedBox(width: 4),
              _refreshButton(s, refreshTooltip),
            ],
          ),
          _captionAndToggle(
            context,
            caption: caption,
            toggleLabel: toggleLabel,
          ),
        ],
      );
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          crossAxisAlignment: CrossAxisAlignment.center,
          children: [
            Expanded(
              child: TextField(
                key: widget.fieldKey,
                controller: widget.controller,
                enabled: widget.enabled,
                scrollPadding: const EdgeInsets.only(bottom: 72),
                onChanged: (value) => widget.onChanged?.call(value),
                decoration: InputDecoration(
                  labelText: widget.labelText,
                  hintText: widget.hintText,
                  isDense: widget.isDense,
                ),
              ),
            ),
            const SizedBox(width: 4),
            _refreshButton(s, refreshTooltip),
          ],
        ),
        if (hasList) ...[
          const SizedBox(height: 2),
          _captionAndToggle(
            context,
            caption: caption,
            toggleLabel: toggleLabel,
          ),
        ],
      ],
    );
  }
}
