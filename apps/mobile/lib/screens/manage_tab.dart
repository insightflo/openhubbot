import 'package:flutter/material.dart';

import '../l10n/app_strings.dart';
import '../state/hub_controller.dart';
import '../theme/app_theme.dart';
import '../widgets/kubai_icon.dart';
import 'hubs_tab.dart';
import 'peers_tab.dart';

/// Unified Manage tab hosting [PeersTab] (segment `0`) and [HubsTab]
/// (segment `1`) inside a nested [IndexedStack] so both keep scroll position
/// and internal state alive while [Offstage] isolates active [Scrollable]s.
class ManageTab extends StatefulWidget {
  const ManageTab({
    super.key,
    required this.controller,
    this.segmentIndex = 0,
    this.onSegmentChanged,
    this.launcher,
    this.isPlayStoreBuild,
    this.onOpenTab,
  });

  final HubController controller;
  final int segmentIndex;
  final ValueChanged<int>? onSegmentChanged;
  final UrlLauncher? launcher;
  final bool? isPlayStoreBuild;
  final ValueChanged<int>? onOpenTab;

  @override
  State<ManageTab> createState() => _ManageTabState();
}

class _ManageTabState extends State<ManageTab> {
  late int _localSegment;

  @override
  void initState() {
    super.initState();
    _localSegment = widget.segmentIndex.clamp(0, 1);
  }

  @override
  void didUpdateWidget(covariant ManageTab oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.segmentIndex != oldWidget.segmentIndex) {
      _localSegment = widget.segmentIndex.clamp(0, 1);
    }
  }

  int get _activeSegment =>
      (widget.onSegmentChanged != null ? widget.segmentIndex : _localSegment)
          .clamp(0, 1);

  void _selectSegment(int index) {
    final next = index.clamp(0, 1);
    if (widget.onSegmentChanged != null) {
      widget.onSegmentChanged!(next);
    } else if (_localSegment != next) {
      setState(() => _localSegment = next);
    }
  }

  @override
  Widget build(BuildContext context) {
    final c = widget.controller;
    final s = AppStrings.of(context, c);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final activeSeg = _activeSegment;
    final botCount = c.botPeers.length;
    final activeFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final inactiveFg = isDark ? AppColors.darkSoft : AppColors.slateLightText;
    final trackBg = isDark ? AppColors.darkPanel : AppColors.lightBg;
    final activeBg = isDark ? AppColors.primaryBg : const Color(0xFFE0F5F1);
    final borderColor = isDark ? AppColors.darkBorder : AppColors.lightBorder;

    Widget buildSegment({
      required Key buttonKey,
      required int index,
      required KubaiIconName icon,
      required String label,
      required String semanticLabel,
    }) {
      final selected = activeSeg == index;
      final fg = selected ? activeFg : inactiveFg;
      return Expanded(
        child: Semantics(
          button: true,
          selected: selected,
          label: semanticLabel,
          child: Material(
            color: selected ? activeBg : Colors.transparent,
            borderRadius: BorderRadius.circular(AppRadius.pill),
            child: InkWell(
              key: buttonKey,
              borderRadius: BorderRadius.circular(AppRadius.pill),
              onTap: () => _selectSegment(index),
              child: ConstrainedBox(
                constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
                child: Center(
                  child: Padding(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 10,
                      vertical: 6,
                    ),
                    child: FittedBox(
                      fit: BoxFit.scaleDown,
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          KubaiDuoIcon(
                            icon,
                            size: 16,
                            color: fg,
                            active: selected,
                          ),
                          const SizedBox(width: 6),
                          Text(
                            label,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            softWrap: false,
                            style: TextStyle(
                              fontSize: 13,
                              fontWeight: selected
                                  ? FontWeight.w700
                                  : FontWeight.w600,
                              color: fg,
                              fontFeatures: const [
                                FontFeature.tabularFigures(),
                              ],
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ),
        ),
      );
    }

    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 8, 12, 6),
          child: Container(
            key: const Key('manage-segment-bar'),
            decoration: BoxDecoration(
              color: trackBg,
              borderRadius: BorderRadius.circular(AppRadius.pill),
              border: Border.all(color: borderColor),
            ),
            padding: const EdgeInsets.all(4),
            child: Row(
              children: [
                buildSegment(
                  buttonKey: const Key('manage-segment-bots-btn'),
                  index: 0,
                  icon: KubaiIconName.bot,
                  label: s.t('봇 ($botCount)', 'Bots ($botCount)'),
                  semanticLabel: s.t('봇 관리 ($botCount)', 'Bots ($botCount)'),
                ),
                const SizedBox(width: 4),
                buildSegment(
                  buttonKey: const Key('manage-segment-hubs-btn'),
                  index: 1,
                  icon: KubaiIconName.hub,
                  label: s.t('허브·설정', 'Hubs & Settings'),
                  semanticLabel: s.t('허브 및 설정', 'Hubs and settings'),
                ),
              ],
            ),
          ),
        ),
        Expanded(
          child: IndexedStack(
            index: activeSeg,
            children: [
              PeersTab(controller: c),
              HubsTab(
                controller: c,
                launcher: widget.launcher,
                isPlayStoreBuild: widget.isPlayStoreBuild,
                onOpenTab: widget.onOpenTab,
              ),
            ],
          ),
        ),
      ],
    );
  }
}
