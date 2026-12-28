import 'package:flutter/material.dart';

import '../../l10n/app_strings.dart';
import '../../models/hub_models.dart';
import '../../state/hub_controller.dart';

/// "앞으로 묻지 않는 일": the rules the owner accepted on HubBot's cards.
///
/// A change applies at once, apart from the sheet's save button. A hub without
/// these rules shows nothing.
class HubBotAskRulesSection extends StatefulWidget {
  const HubBotAskRulesSection({super.key, required this.controller});

  final HubController controller;

  @override
  State<HubBotAskRulesSection> createState() => _HubBotAskRulesSectionState();
}

class _HubBotAskRulesSectionState extends State<HubBotAskRulesSection> {
  List<HubBotAskRule>? _rules;
  String? _error;
  bool _changing = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final rules = await widget.controller.fetchHubBotAskRules();
      if (mounted) setState(() => _rules = rules);
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    }
  }

  Future<void> _change(Future<void> Function() change) async {
    setState(() {
      _changing = true;
      _error = null;
    });
    try {
      await change();
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    }
    await _load();
    if (mounted) setState(() => _changing = false);
  }

  @override
  Widget build(BuildContext context) {
    final rules = _rules;
    if (rules == null && _error == null) return const SizedBox.shrink();
    final s = AppStrings.of(context, widget.controller);
    final cs = Theme.of(context).colorScheme;
    final small = TextStyle(
      fontSize: 11.5,
      height: 1.35,
      color: cs.onSurface.withValues(alpha: 0.72),
    );
    return Padding(
      key: const ValueKey('hubbot-ask-rules'),
      padding: const EdgeInsets.symmetric(vertical: 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            s.t('앞으로 묻지 않는 일', 'No longer asked'),
            style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
          ),
          const SizedBox(height: 2),
          Text(
            s.t(
              '카드에서 수락하신 일은 묻지 않고 하고 결과만 알려 드립니다. 끄면 바로 다시 묻습니다. 돈, 삭제, 외부 발행·발송, 배포, 비밀값은 규칙이 있어도 묻습니다.',
              'What you accepted on a card is done without asking. Switch one off and HubBot asks again at once. Money, deletion, publishing or sending outside, deploys and secrets still ask.',
            ),
            style: small,
          ),
          if (rules != null && rules.isEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(
                s.t(
                  '아직 없습니다. 같은 일을 거듭 승인하시면 허브봇이 카드로 여쭙니다.',
                  'None yet. HubBot asks on a card once you have approved the same thing more than once.',
                ),
                style: small,
              ),
            ),
          for (final rule in rules ?? const <HubBotAskRule>[])
            _rule(rule, s, small),
          if (_error != null)
            Text(
              _error!,
              style: TextStyle(fontSize: 11.5, color: cs.error),
            ),
        ],
      ),
    );
  }

  Widget _rule(HubBotAskRule rule, AppStrings s, TextStyle small) {
    final controller = widget.controller;
    final used = rule.usedCount == 0
        ? s.t('아직 쓴 적 없음', 'Not used yet')
        : s.t(
            '${rule.usedCount}번 묻지 않고 함',
            'Used ${rule.usedCount} times',
          );
    return Row(
      children: [
        Expanded(
          child: SwitchListTile(
            key: ValueKey('hubbot-ask-rule-${rule.id}-switch'),
            contentPadding: EdgeInsets.zero,
            title: Text(rule.words, style: const TextStyle(fontSize: 13)),
            subtitle: Text(
              [
                if (rule.kind.isNotEmpty) rule.kind,
                ...rule.botNames,
                used,
              ].join(' · '),
              style: small,
            ),
            value: rule.enabled,
            onChanged: _changing
                ? null
                : (value) => _change(
                    () => controller.setHubBotAskRule(rule.id, enabled: value),
                  ),
          ),
        ),
        IconButton(
          key: ValueKey('hubbot-ask-rule-${rule.id}-delete'),
          tooltip: s.t('규칙 삭제', 'Delete the rule'),
          icon: const Icon(Icons.delete_outline, size: 20),
          onPressed: _changing
              ? null
              : () => _change(() => controller.deleteHubBotAskRule(rule.id)),
        ),
      ],
    );
  }
}
