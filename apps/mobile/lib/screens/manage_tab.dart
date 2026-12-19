import 'package:flutter/material.dart';

import '../state/hub_controller.dart';
import 'hubs_tab.dart';

/// Unified Manage tab that renders [HubsTab] directly.
///
/// The retired `봇 | 허브·설정` top segmented switcher was removed to reclaim
/// vertical space; the HubsTab `연결된 봇 · 서비스` bot strip is now the
/// unified entry point for per-bot settings (avatar tap) and new bot
/// registration (`+`). [PeersTab] stays available in `peers_tab.dart` for
/// isolated unit tests and future surfaces.
class ManageTab extends StatelessWidget {
  const ManageTab({
    super.key,
    required this.controller,
    this.launcher,
    this.isPlayStoreBuild,
    this.onOpenTab,
  });

  final HubController controller;
  final UrlLauncher? launcher;
  final bool? isPlayStoreBuild;
  final ValueChanged<int>? onOpenTab;

  @override
  Widget build(BuildContext context) {
    return HubsTab(
      controller: controller,
      launcher: launcher,
      isPlayStoreBuild: isPlayStoreBuild,
      onOpenTab: onOpenTab,
    );
  }
}
