import 'package:flutter/material.dart';

import '../l10n/app_strings.dart';
import '../theme/app_theme.dart';

/// Desktop / AI-app (OAuth & non-OAuth) connection steps shown inside the
/// PeersTab connect sheet. Matches `CLAUDE_CONNECT_GUIDE_SOURCE` in the web
/// dashboard so Claude/ChatGPT OAuth connectors always receive the clean
/// `<origin>/mcp` URL (no `?peer=` query and no embedded token).
class DesktopConnectSteps extends StatelessWidget {
  const DesktopConnectSteps({
    super.key,
    required this.s,
    required this.isDark,
    required this.monoAccent,
    required this.oauthMcpUrl,
    required this.mcpJson,
    required this.snippetToken,
    required this.stepTitle,
    required this.noteText,
    required this.onCopy,
  });

  final AppStrings s;
  final bool isDark;
  final Color monoAccent;
  final String oauthMcpUrl;
  final String mcpJson;
  final String? snippetToken;
  final Widget Function(String label) stepTitle;
  final Widget Function(String label) noteText;
  final void Function(String label, String value) onCopy;

  static const List<String> _limitsKo = <String>[
    '허브가 Claude를 먼저 깨울 수 없습니다.',
    '90분 접속이 없으면 오프라인으로 표시됩니다(고장 아님).',
    '한 계정의 모든 대화가 받은함 1개를 함께 씁니다.',
    '30일 미사용 또는 허브 토큰 교체 시 다시 로그인합니다.',
  ];

  static const List<String> _limitsEn = <String>[
    'The hub cannot wake Claude proactively.',
    'Idle for 90 minutes displays offline (not a failure).',
    'All chats on one Claude account share one inbox.',
    'Reconnect after 30 days idle or after rotating the hub token.',
  ];

  @override
  Widget build(BuildContext context) {
    final mutedColor = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    final panelBg = isDark ? AppColors.darkPanel : AppColors.lightBg;
    final borderColor = isDark ? AppColors.darkBorder : AppColors.lightBorder;
    final limits = <String>[
      for (var i = 0; i < _limitsKo.length; i++) s.t(_limitsKo[i], _limitsEn[i]),
    ];

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        stepTitle(
          s.t(
            '1 · Claude · ChatGPT (OAuth 커넥터)',
            '1 · Claude · ChatGPT (OAuth connector)',
          ),
        ),
        noteText(
          s.t(
            '메뉴: Customize > Connectors > Add > Add custom connector\n아래 /mcp 주소만 입력하고 Continue → Add → Connect를 누른 뒤, 허브 승인 화면에서 계정마다 다른 봇 이름을 적고 승인하세요. (커넥터 등록 칸에 허브 토큰·?peer= 쿼리는 넣지 않음)',
            'Menu: Customize > Connectors > Add > Add custom connector\nPaste only the /mcp URL below, click Continue → Add → Connect, then enter a unique bot name and approve on the hub screen. (Do not paste a hub token or ?peer= query here.)',
          ),
        ),
        const SizedBox(height: 6),
        SelectableText(
          oauthMcpUrl,
          key: const ValueKey('connect-desktop-mcp-url'),
          style: TextStyle(
            fontFamily: 'monospace',
            fontSize: 12,
            color: monoAccent,
          ),
        ),
        const SizedBox(height: 8),
        Row(
          children: [
            Expanded(
              child: OutlinedButton.icon(
                key: const ValueKey('connect-desktop-url-copy-btn'),
                onPressed: () =>
                    onCopy(s.t('연결 주소', 'connection URL'), oauthMcpUrl),
                icon: const Icon(Icons.link, size: 16),
                label: Text(
                  s.t('주소 복사', 'Copy URL'),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: OutlinedButton.icon(
                key: const ValueKey('connect-desktop-json-copy-btn'),
                onPressed: () =>
                    onCopy(s.t('설정 JSON', 'settings JSON'), mcpJson),
                icon: const Icon(Icons.code, size: 16),
                label: Text(
                  s.t('JSON 복사', 'Copy JSON'),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 6),
        Text(
          s.t(
            'OAuth 미지원 앱(Cursor 등)만 위 [JSON 복사] 또는 아래 허브 토큰 헤더를 사용하세요.',
            'Only apps without OAuth (Cursor, etc.) need [Copy JSON] above or the hub token header below.',
          ),
          style: TextStyle(fontSize: 11.5, height: 1.35, color: mutedColor),
        ),
        if (snippetToken != null) ...[
          const SizedBox(height: 8),
          SizedBox(
            width: double.infinity,
            child: FilledButton.tonalIcon(
              key: const ValueKey('connect-desktop-token-copy-btn'),
              onPressed: () =>
                  onCopy(s.t('허브 토큰', 'hub token'), snippetToken!),
              icon: const Icon(Icons.key_outlined, size: 16),
              label: Text(
                s.t('허브 토큰 복사 (OAuth 미지원 앱용)', 'Copy hub token (non-OAuth)'),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              ),
            ),
          ),
        ],
        const SizedBox(height: 10),
        Semantics(
          container: true,
          child: Container(
            key: const ValueKey('connect-desktop-oauth-limits'),
            width: double.infinity,
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
            decoration: BoxDecoration(
              color: panelBg,
              borderRadius: BorderRadius.circular(AppRadius.sm),
              border: Border.all(color: borderColor),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  s.t('알아둘 한계 (4가지)', 'Operational limits (4)'),
                  style: const TextStyle(
                    fontSize: 11.5,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 4),
                for (final item in limits)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 2),
                    child: Text(
                      '• $item',
                      style: TextStyle(
                        fontSize: 11.5,
                        height: 1.35,
                        color: mutedColor,
                      ),
                    ),
                  ),
                const SizedBox(height: 2),
                Text(
                  s.t(
                    'Claude 메뉴 이름은 12-28 공식 문서 기준이며 변경될 수 있습니다.',
                    'Claude menu labels match official docs as of 2026-12-28 and may change.',
                  ),
                  style: TextStyle(fontSize: 10.5, color: mutedColor),
                ),
              ],
            ),
          ),
        ),
        stepTitle(s.t('2 · 연결 확인하기', '2 · Check the connection')),
        noteText(
          s.t(
            '설정을 저장한 뒤 앱에서 "연결된 봇 목록 보여줘"라고 말해보세요. 성공하면 바로 온라인이 됩니다.',
            'After saving the settings, ask the app to "Show the connected bots." If it succeeds, the bot comes online right away.',
          ),
        ),
      ],
    );
  }
}
