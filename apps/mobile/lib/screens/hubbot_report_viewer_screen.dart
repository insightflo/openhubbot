import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:intl/intl.dart';
import 'package:url_launcher/url_launcher.dart';

import '../l10n/app_strings.dart';
import '../models/hub_models.dart';
import '../services/hub_api_client.dart';
import '../state/hub_controller.dart';
import '../theme/app_theme.dart';
import '../widgets/app_sheet.dart';
import '../widgets/link_safety_sheet.dart';
import '../widgets/rich_message_body.dart';

/// Single brand accent (`--teal`) resolved per theme for WCAG AA contrast:
/// the bright mint `AppColors.teal` on dark surfaces, the deep teal
/// `AppColors.lightTeal` on light surfaces. No secondary brand accents.
Color _accentFor(bool isDark) => isDark ? AppColors.teal : AppColors.lightTeal;

/// KO/EN timestamp for report headers (`M/d HH:mm`, year prefix when old).
String formatReportTimestamp(int epochMs, AppStrings s) {
  if (epochMs <= 0) return '';
  final dt = DateTime.fromMillisecondsSinceEpoch(epochMs);
  final now = DateTime.now();
  final sameYear = dt.year == now.year;
  if (s.isEnglish) {
    return DateFormat(sameYear ? 'MMM d, HH:mm' : 'MMM d, y · HH:mm').format(
      dt,
    );
  }
  return DateFormat(sameYear ? 'M/d HH:mm' : 'yyyy/M/d HH:mm').format(dt);
}

// ---------------------------------------------------------------------------
// Readable full-screen viewer
// ---------------------------------------------------------------------------

/// Full-screen readable HubBot report document viewer.
///
/// Renders the report as a comfortable document: category pill, fully
/// wrapping headline, timestamp, executive summary callout and the Markdown
/// body through the shared [RichMessageBody] renderer (zero new markdown
/// dependencies). AppBar actions copy the raw Markdown and toggle the
/// published/archived state via `PATCH /api/hubbot/reports/:id`.
///
/// Layout stays overflow-free at `360x640` with `1.3x` text scaling in both
/// themes; loading and error states both offer a clean retry path.
class HubBotReportViewerScreen extends StatefulWidget {
  const HubBotReportViewerScreen({
    super.key,
    required this.controller,
    required this.reportId,
    this.initialTitle,
  });

  final HubController controller;

  /// Server id of the report document to load.
  final int reportId;

  /// Marker title (`[[report:<id>|<title>]]`) shown while loading so the
  /// screen never opens onto a blank headline.
  final String? initialTitle;

  @override
  State<HubBotReportViewerScreen> createState() =>
      _HubBotReportViewerScreenState();
}

class _HubBotReportViewerScreenState extends State<HubBotReportViewerScreen> {
  HubBotReport? _report;
  bool _loading = true;
  bool _statusBusy = false;
  String? _error;

  HubApiClient? get _client => widget.controller.client;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final client = _client;
    if (client == null) {
      setState(() {
        _loading = false;
        _error = _strings().t(
          '허브에 연결되어 있지 않아 보고서를 불러올 수 없습니다.',
          'Cannot load the report without a connected hub.',
        );
      });
      return;
    }
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final report = await client.fetchHubBotReport(widget.reportId);
      if (!mounted) return;
      setState(() {
        _report = report;
        _loading = false;
        _error = null;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = e is HubApiException ? e.message : e.toString();
      });
    }
  }

  AppStrings _strings() => AppStrings.of(context, widget.controller);

  /// Resolves the report's HTML view URL against the active hub base URL.
  /// Absolute URLs pass through untouched; hub-relative paths resolve
  /// against `HubApiClient.baseUrl`.
  Uri? _resolveHtmlUrl(HubBotReport report) {
    final raw = report.htmlViewUrl.trim();
    if (raw.isEmpty) return null;
    final parsed = Uri.parse(raw);
    if (parsed.hasScheme) return parsed;
    final base = (_client?.baseUrl ?? '').trim();
    if (base.isEmpty) return null;
    return Uri.parse(base).resolve(raw.startsWith('/') ? raw : '/$raw');
  }

  Future<void> _openHtmlReport(HubBotReport report) async {
    final uri = _resolveHtmlUrl(report);
    if (uri == null) return;
    final s = _strings();
    try {
      final ok = await launchUrl(uri, mode: LaunchMode.inAppBrowserView);
      if (!ok && mounted) {
        ScaffoldMessenger.of(context)
          ..hideCurrentSnackBar()
          ..showSnackBar(
            SnackBar(
              duration: const Duration(seconds: 3),
              content: Text(
                s.t('HTML 보고서를 열 수 없습니다.', 'Could not open the HTML report.'),
              ),
            ),
          );
      }
    } catch (_) {
      if (mounted) {
        ScaffoldMessenger.of(context)
          ..hideCurrentSnackBar()
          ..showSnackBar(
            SnackBar(
              duration: const Duration(seconds: 3),
              content: Text(
                s.t('HTML 보고서를 열 수 없습니다.', 'Could not open the HTML report.'),
              ),
            ),
          );
      }
    }
  }

  void _copyMarkdown() {
    final body = _report?.bodyMd.trim() ?? '';
    if (body.isEmpty || _statusBusy) return;
    final s = _strings();
    Clipboard.setData(ClipboardData(text: body));
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            s.t('보고서 마크다운을 복사했습니다.', 'Report markdown copied.'),
          ),
        ),
      );
  }

  Future<void> _toggleArchive() async {
    final report = _report;
    final client = _client;
    if (report == null || client == null || _statusBusy) return;
    final s = _strings();
    final next = report.isArchived ? 'published' : 'archived';
    setState(() => _statusBusy = true);
    try {
      final updated = await client.updateHubBotReportStatus(report.id, next);
      if (!mounted) return;
      setState(() {
        _report = updated;
        _statusBusy = false;
      });
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 2),
            content: Text(
              updated.isArchived
                  ? s.t('보고서를 보관했습니다.', 'Report archived.')
                  : s.t('보고서를 다시 게시했습니다.', 'Report restored.'),
            ),
          ),
        );
    } catch (e) {
      if (!mounted) return;
      setState(() => _statusBusy = false);
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 3),
            content: Text(
              e is HubApiException
                  ? e.message
                  : s.t('상태 변경에 실패했습니다.', 'Failed to update the status.'),
            ),
          ),
        );
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = _strings();
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final report = _report;
    final headline = (report?.title.trim().isNotEmpty ?? false)
        ? report!.title.trim()
        : (widget.initialTitle?.trim().isNotEmpty ?? false)
        ? widget.initialTitle!.trim()
        : s.t('보고서', 'Report');

    return Scaffold(
      key: const ValueKey('hubbot-report-viewer'),
      appBar: AppBar(
        titleSpacing: 0,
        title: Text(
          headline,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: const TextStyle(
            fontSize: 15.5,
            fontWeight: FontWeight.w700,
            letterSpacing: -0.2,
          ),
        ),
        actions: [
          if (report != null) ...[
            IconButton(
              key: const ValueKey('hubbot-report-viewer-copy-btn'),
              constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
              tooltip: s.t('마크다운 복사', 'Copy Markdown'),
              icon: const Icon(Icons.copy_rounded, size: 20),
              onPressed: report.hasBody ? _copyMarkdown : null,
            ),
            IconButton(
              key: const ValueKey('hubbot-report-viewer-archive-btn'),
              constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
              tooltip: report.isArchived
                  ? s.t('보고서 복원', 'Restore report')
                  : s.t('보고서 보관', 'Archive report'),
              icon: _statusBusy
                  ? const SizedBox(
                      width: 18,
                      height: 18,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : Icon(
                      report.isArchived
                          ? Icons.unarchive_outlined
                          : Icons.archive_outlined,
                      size: 20,
                    ),
              onPressed: _statusBusy ? null : _toggleArchive,
            ),
            const SizedBox(width: 4),
          ],
        ],
      ),
      body: SafeArea(
        child: _loading
            ? Center(
                key: const ValueKey('hubbot-report-viewer-loading'),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    const CircularProgressIndicator(strokeWidth: 2.4),
                    const SizedBox(height: 12),
                    Text(
                      s.t('보고서를 불러오는 중...', 'Loading report...'),
                      style: TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w600,
                        color: Theme.of(
                          context,
                        ).colorScheme.onSurface.withValues(alpha: 0.66),
                      ),
                    ),
                  ],
                ),
              )
            : (_error != null)
            ? _buildError(s)
            : _buildDocument(context, s, isDark, report!),
      ),
    );
  }

  Widget _buildError(AppStrings s) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    return Center(
      key: const ValueKey('hubbot-report-viewer-error'),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 32),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(
              Icons.cloud_off_rounded,
              size: 34,
              color: Theme.of(
                context,
              ).colorScheme.onSurface.withValues(alpha: 0.45),
            ),
            const SizedBox(height: 10),
            Text(
              _error!.trim(),
              textAlign: TextAlign.center,
              maxLines: 4,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 13,
                fontWeight: FontWeight.w600,
                height: 1.45,
                color: isDark ? AppColors.rose : AppColors.roseLightText,
              ),
            ),
            const SizedBox(height: 14),
            FilledButton.icon(
              key: const ValueKey('hubbot-report-viewer-retry-btn'),
              onPressed: _load,
              icon: const Icon(Icons.refresh_rounded, size: 17),
              label: Text(s.t('다시 시도', 'Retry')),
              style: FilledButton.styleFrom(
                minimumSize: const Size(0, 44),
                backgroundColor: _accentFor(isDark),
                foregroundColor: isDark ? AppColors.darkOnTeal : Colors.white,
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildDocument(
    BuildContext context,
    AppStrings s,
    bool isDark,
    HubBotReport report,
  ) {
    final fg = isDark ? AppColors.darkText : AppColors.lightText;
    final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    final accent = _accentFor(isDark);
    final time = formatReportTimestamp(report.updatedAt > 0
        ? report.updatedAt
        : report.createdAt, s);

    return SingleChildScrollView(
      key: const ValueKey('hubbot-report-viewer-scroll'),
      keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
      padding: const EdgeInsets.fromLTRB(20, 18, 20, 36),
      child: SizedBox(
        width: double.infinity,
        child: SelectionArea(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Wrap(
                spacing: 8,
                runSpacing: 4,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  _buildCategoryPill(report, accent, isDark),
                  if (time.isNotEmpty)
                    Text(
                      time,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 11.5,
                        fontWeight: FontWeight.w600,
                        fontFeatures: const [
                          FontFeature.tabularFigures(),
                        ],
                        color: muted,
                      ),
                    ),
                ],
              ),
              const SizedBox(height: 10),
              // Full-wrap headline: no maxLines cap, no ellipsis, so long
              // report titles are never silently cut.
              Text(
                report.title.trim().isNotEmpty
                    ? report.title.trim()
                    : s.t('보고서', 'Report'),
                key: const ValueKey('hubbot-report-viewer-title'),
                style: TextStyle(
                  fontSize: 21,
                  fontWeight: FontWeight.w800,
                  height: 1.28,
                  letterSpacing: -0.35,
                  color: fg,
                ),
              ),
              if (report.summary.trim().isNotEmpty) ...[
                const SizedBox(height: 12),
                _buildSummaryCallout(s, isDark, accent, fg),
              ],
              if (report.hasHtml && report.htmlViewUrl.trim().isNotEmpty) ...[
                const SizedBox(height: 14),
                _buildOpenHtmlButton(s, isDark, accent, report),
              ],
              const SizedBox(height: 16),
              Divider(
                height: 1,
                thickness: 0.8,
                color: fg.withValues(alpha: isDark ? 0.14 : 0.12),
              ),
              const SizedBox(height: 12),
              if (report.hasBody)
                RichMessageBody(
                  key: const ValueKey('hubbot-report-viewer-body'),
                  text: report.bodyMd.trim(),
                  baseStyle: TextStyle(
                    fontSize: 15,
                    height: 1.65,
                    letterSpacing: -0.1,
                    color: fg,
                  ),
                  isDark: isDark,
                  isMine: false,
                  onOpenLink: (url, label) => unawaited(
                    showLinkSafetySheet(
                      context,
                      widget.controller,
                      url: url,
                      linkLabel: label,
                    ),
                  ),
                )
              else
                Text(
                  s.t('본문이 비어 있는 보고서입니다.', 'This report has an empty body.'),
                  style: TextStyle(
                    fontSize: 13.5,
                    fontWeight: FontWeight.w600,
                    color: muted,
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }

  /// Prominent single-accent CTA that opens the hub-rendered HTML report
  /// view in the in-app browser. Full-width so it reads as the primary
  /// action without competing accents (UI Gate: single teal accent).
  Widget _buildOpenHtmlButton(
    AppStrings s,
    bool isDark,
    Color accent,
    HubBotReport report,
  ) {
    return SizedBox(
      width: double.infinity,
      child: FilledButton.icon(
        key: const ValueKey('report-viewer-open-html-btn'),
        onPressed: () => unawaited(_openHtmlReport(report)),
        icon: const Icon(Icons.open_in_new_rounded, size: 17),
        label: Text(s.t('HTML 보고서로 보기', 'View as HTML report')),
        style: FilledButton.styleFrom(
          minimumSize: const Size(0, 46),
          backgroundColor: accent,
          foregroundColor: isDark ? AppColors.darkOnTeal : Colors.white,
        ),
      ),
    );
  }

  Widget _buildCategoryPill(HubBotReport report, Color accent, bool isDark) {
    return Container(
      key: const ValueKey('hubbot-report-viewer-category'),
      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 3),
      decoration: BoxDecoration(
        color: accent.withValues(alpha: isDark ? 0.13 : 0.09),
        borderRadius: BorderRadius.circular(AppRadius.pill),
        border: Border.all(color: accent.withValues(alpha: 0.42), width: 1),
      ),
      child: Text(
        report.categoryLabel(en: _strings().isEnglish),
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: TextStyle(
          fontSize: 11.5,
          fontWeight: FontWeight.w800,
          letterSpacing: -0.1,
          color: accent,
        ),
      ),
    );
  }

  Widget _buildSummaryCallout(
    AppStrings s,
    bool isDark,
    Color accent,
    Color fg,
  ) {
    return Container(
      key: const ValueKey('hubbot-report-viewer-summary'),
      width: double.infinity,
      padding: const EdgeInsets.fromLTRB(14, 12, 14, 12),
      decoration: BoxDecoration(
        color: accent.withValues(alpha: isDark ? 0.10 : 0.07),
        borderRadius: BorderRadius.circular(AppRadius.card),
        border: Border.all(color: accent.withValues(alpha: 0.38), width: 1),
      ),
      clipBehavior: Clip.antiAlias,
      // IntrinsicHeight lets the 3px accent bar stretch to the callout height
      // without ever asking for an infinite cross-axis constraint.
      child: IntrinsicHeight(
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Container(
              key: const ValueKey('hubbot-report-viewer-summary-accent'),
              width: 3,
              color: accent,
            ),
            Expanded(
              child: Padding(
                padding: const EdgeInsets.fromLTRB(12, 11, 13, 11),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      s.t('요약', 'Summary'),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w800,
                        letterSpacing: -0.1,
                        color: accent,
                      ),
                    ),
                    const SizedBox(height: 3),
                    Text(
                      _report!.summary.trim(),
                      style: TextStyle(
                        fontSize: 13.5,
                        fontWeight: FontWeight.w600,
                        height: 1.5,
                        color: fg.withValues(alpha: isDark ? 0.94 : 0.96),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Reports list sheet (search + category chips)
// ---------------------------------------------------------------------------

/// Opens the HubBot reports browser as a modal bottom sheet.
Future<void> showHubBotReportsListSheet(
  BuildContext context,
  HubController controller,
) async {
  await showAppModalBottomSheet<void>(
    context: context,
    builder: (_) => HubBotReportsListSheet(controller: controller),
  );
}

/// Clean list of published HubBot reports with a search field, category
/// filter chips and tap-to-open rows that push [HubBotReportViewerScreen].
///
/// Older hubs without the `/api/hubbot/reports` route (404/405/501) degrade
/// to a calm empty state instead of an error banner. The sheet stays
/// overflow-free at `360x640` with `1.3x` text scaling.
class HubBotReportsListSheet extends StatefulWidget {
  const HubBotReportsListSheet({super.key, required this.controller});

  final HubController controller;

  @override
  State<HubBotReportsListSheet> createState() => _HubBotReportsListSheetState();
}

class _HubBotReportsListSheetState extends State<HubBotReportsListSheet> {
  final TextEditingController _searchCtrl = TextEditingController();
  Timer? _searchDebounce;

  List<HubBotReport> _reports = const <HubBotReport>[];
  bool _loading = true;
  bool _legacyHub = false;
  String? _error;

  /// 'all' or one of the filterable canonical categories.
  String _category = 'all';

  static const Duration _kSearchDebounce = Duration(milliseconds: 300);

  @override
  void initState() {
    super.initState();
    _reload();
  }

  @override
  void dispose() {
    _searchDebounce?.cancel();
    _searchCtrl.dispose();
    super.dispose();
  }

  AppStrings get _s => AppStrings.of(context, widget.controller);

  HubApiClient? get _client => widget.controller.client;

  List<(String, String, String)> _filters(AppStrings s) => <(String, String, String)>[
    ('all', s.t('전체', 'All'), 'hubbot-reports-filter-all'),
    ('briefing', s.t('브리핑', 'Briefing'), 'hubbot-reports-filter-briefing'),
    ('analysis', s.t('분석', 'Analysis'), 'hubbot-reports-filter-analysis'),
    ('incident', s.t('장애', 'Incident'), 'hubbot-reports-filter-incident'),
    ('progress', s.t('진행', 'Progress'), 'hubbot-reports-filter-progress'),
    ('decision', s.t('결정', 'Decision'), 'hubbot-reports-filter-decision'),
  ];

  Future<void> _reload() async {
    final client = _client;
    if (client == null) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _legacyHub = false;
        _error = _s.t(
          '허브에 연결되어 있지 않습니다.',
          'No hub is connected.',
        );
      });
      return;
    }
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final reports = await client.fetchHubBotReports(
        query: _searchCtrl.text.trim(),
        category: _category == 'all' ? null : _category,
        status: 'published',
      );
      if (!mounted) return;
      setState(() {
        _reports = reports;
        _loading = false;
        _legacyHub = false;
        _error = null;
      });
    } on HubApiException catch (e) {
      if (!mounted) return;
      if (e.statusCode == 404 || e.statusCode == 405 || e.statusCode == 501) {
        // Older hub without the reports route: calm empty state.
        setState(() {
          _reports = const <HubBotReport>[];
          _loading = false;
          _legacyHub = true;
          _error = null;
        });
        return;
      }
      setState(() {
        _loading = false;
        _error = e.message;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = e.toString();
      });
    }
  }

  void _onSearchChanged(String value) {
    _searchDebounce?.cancel();
    _searchDebounce = Timer(_kSearchDebounce, _reload);
  }

  void _openReport(HubBotReport report) {
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => HubBotReportViewerScreen(
          controller: widget.controller,
          reportId: report.id,
          initialTitle: report.title,
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final s = _s;
    final isDark = Theme.of(context).brightness == Brightness.dark;

    return AppSheetSafeArea(
      child: ConstrainedBox(
        constraints: BoxConstraints(
          maxHeight: MediaQuery.sizeOf(context).height * 0.88,
        ),
        child: Padding(
          padding: const EdgeInsets.fromLTRB(18, 14, 18, 12),
          child: Column(
            key: const ValueKey('hubbot-reports-sheet'),
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              _buildHeader(s),
              const SizedBox(height: 10),
              _buildSearchField(s, isDark),
              const SizedBox(height: 8),
              _buildFilterChips(s),
              const SizedBox(height: 10),
              Flexible(
                child: SingleChildScrollView(
                  key: const ValueKey('hubbot-reports-list-scroll'),
                  keyboardDismissBehavior:
                      ScrollViewKeyboardDismissBehavior.onDrag,
                  padding: const EdgeInsets.only(bottom: 4),
                  child: _buildListBody(s, isDark),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildHeader(AppStrings s) {
    return Row(
      children: [
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                s.t('허브봇 보고서', 'HubBot Reports'),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  fontSize: 17,
                  fontWeight: FontWeight.w700,
                  letterSpacing: -0.2,
                ),
              ),
              const SizedBox(height: 2),
              Text(
                s.t('브리핑 · 분석 · 장애 기록을 한 곳에서', 'Briefings, analysis and incidents'),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 11.5,
                  color: Theme.of(
                    context,
                  ).colorScheme.onSurface.withValues(alpha: 0.66),
                ),
              ),
            ],
          ),
        ),
        IconButton(
          key: const ValueKey('hubbot-reports-close-btn'),
          tooltip: s.t('닫기', 'Close'),
          constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
          onPressed: () => Navigator.of(context).maybePop(),
          icon: const Icon(Icons.close_rounded, size: 20),
        ),
      ],
    );
  }

  Widget _buildSearchField(AppStrings s, bool isDark) {
    final accent = _accentFor(isDark);
    return TextField(
      key: const ValueKey('hubbot-reports-search-field'),
      controller: _searchCtrl,
      onChanged: _onSearchChanged,
      textInputAction: TextInputAction.search,
      onSubmitted: (_) => _reload(),
      maxLines: 1,
      style: TextStyle(
        fontSize: 14,
        color: isDark ? AppColors.darkText : AppColors.lightText,
      ),
      decoration: InputDecoration(
        hintText: s.t('제목 · 요약 검색', 'Search titles and summaries'),
        hintStyle: TextStyle(
          fontSize: 13.5,
          color: Theme.of(
            context,
          ).colorScheme.onSurface.withValues(alpha: 0.45),
        ),
        prefixIcon: Icon(
          Icons.search_rounded,
          size: 19,
          color: Theme.of(context).colorScheme.onSurface.withValues(
            alpha: 0.55,
          ),
        ),
        suffixIcon: (_searchCtrl.text.trim().isNotEmpty && !_loading)
            ? IconButton(
                key: const ValueKey('hubbot-reports-search-clear-btn'),
                tooltip: s.t('검색어 지우기', 'Clear search'),
                icon: Icon(
                  Icons.close_rounded,
                  size: 17,
                  color: Theme.of(
                    context,
                  ).colorScheme.onSurface.withValues(alpha: 0.55),
                ),
                onPressed: () {
                  _searchCtrl.clear();
                  _reload();
                },
              )
            : null,
        isDense: true,
        filled: true,
        fillColor: isDark ? AppColors.darkCard : AppColors.lightCard,
        contentPadding: const EdgeInsets.symmetric(
          horizontal: 12,
          vertical: 11,
        ),
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(AppRadius.md),
          borderSide: BorderSide(
            color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
          ),
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(AppRadius.md),
          borderSide: BorderSide(
            color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
          ),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(AppRadius.md),
          borderSide: BorderSide(color: accent, width: 1.2),
        ),
      ),
    );
  }

  Widget _buildFilterChips(AppStrings s) {
    return Wrap(
      key: const ValueKey('hubbot-reports-filters'),
      spacing: 6,
      runSpacing: 6,
      children: [
        for (final (value, label, key) in _filters(s))
          ChoiceChip(
            key: ValueKey(key),
            label: Text(
              label,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
            ),
            selected: _category == value,
            showCheckmark: false,
            materialTapTargetSize: MaterialTapTargetSize.padded,
            visualDensity: VisualDensity.compact,
            labelPadding: const EdgeInsets.symmetric(horizontal: 6),
            onSelected: (_) {
              if (_category == value) return;
              setState(() => _category = value);
              _reload();
            },
          ),
      ],
    );
  }

  Widget _buildListBody(AppStrings s, bool isDark) {
    if (_loading) {
      return const Padding(
        key: ValueKey('hubbot-reports-list-loading'),
        padding: EdgeInsets.symmetric(vertical: 22),
        child: Center(
          child: SizedBox(
            width: 20,
            height: 20,
            child: CircularProgressIndicator(strokeWidth: 2),
          ),
        ),
      );
    }
    if (_error != null) {
      final accent = _accentFor(isDark);
      return Padding(
        key: const ValueKey('hubbot-reports-list-error'),
        padding: const EdgeInsets.symmetric(vertical: 10),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Semantics(
              liveRegion: true,
              child: Text(
                _error!.trim(),
                maxLines: 3,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                  height: 1.45,
                  color: isDark ? AppColors.rose : AppColors.roseLightText,
                ),
              ),
            ),
            const SizedBox(height: 8),
            FilledButton.icon(
              key: const ValueKey('hubbot-reports-list-retry-btn'),
              onPressed: _reload,
              icon: const Icon(Icons.refresh_rounded, size: 16),
              label: Text(s.t('다시 시도', 'Retry')),
              style: FilledButton.styleFrom(
                minimumSize: const Size(0, 40),
                visualDensity: VisualDensity.compact,
                backgroundColor: accent,
                foregroundColor: isDark ? AppColors.darkOnTeal : Colors.white,
              ),
            ),
          ],
        ),
      );
    }
    if (_reports.isEmpty) {
      return Padding(
        key: const ValueKey('hubbot-reports-empty'),
        padding: const EdgeInsets.symmetric(vertical: 18),
        child: Center(
          child: Column(
            children: [
              Icon(
                Icons.article_outlined,
                size: 26,
                color: Theme.of(
                  context,
                ).colorScheme.onSurface.withValues(alpha: 0.4),
              ),
              const SizedBox(height: 8),
              Text(
                _legacyHub
                    ? s.t(
                        '이 허브에는 아직 보고서 기능이 없습니다.',
                        'This hub does not support reports yet.',
                      )
                    : s.t('보고서가 없습니다.', 'No reports yet.'),
                textAlign: TextAlign.center,
                style: TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w600,
                  color: Theme.of(
                    context,
                  ).colorScheme.onSurface.withValues(alpha: 0.62),
                ),
              ),
            ],
          ),
        ),
      );
    }
    return Column(
      key: const ValueKey('hubbot-reports-list'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        for (final report in _reports)
          _buildReportRow(context, s, isDark, report),
      ],
    );
  }

  Widget _buildReportRow(
    BuildContext context,
    AppStrings s,
    bool isDark,
    HubBotReport report,
  ) {
    final accent = _accentFor(isDark);
    final fg = isDark ? AppColors.darkText : AppColors.lightText;
    final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    final surface = isDark ? AppColors.darkCard : AppColors.lightCard;
    final hairline = isDark ? AppColors.darkBorder : AppColors.lightBorder;
    final time = formatReportTimestamp(
      report.updatedAt > 0 ? report.updatedAt : report.createdAt,
      s,
    );

    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Material(
        color: surface,
        borderRadius: BorderRadius.circular(AppRadius.card),
        clipBehavior: Clip.antiAlias,
        child: InkWell(
          key: ValueKey('hubbot-report-row-${report.id}'),
          borderRadius: BorderRadius.circular(AppRadius.card),
          onTap: () => _openReport(report),
          child: Container(
            width: double.infinity,
            padding: const EdgeInsets.fromLTRB(14, 12, 14, 12),
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(AppRadius.card),
              border: Border.all(color: hairline, width: 1),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                SizedBox(
                  width: double.infinity,
                  child: Wrap(
                    alignment: WrapAlignment.spaceBetween,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    spacing: 8,
                    runSpacing: 4,
                    children: [
                      Wrap(
                        spacing: 6,
                        runSpacing: 4,
                        crossAxisAlignment: WrapCrossAlignment.center,
                        children: [
                          Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 8,
                              vertical: 2,
                            ),
                            decoration: BoxDecoration(
                              color: accent.withValues(
                                alpha: isDark ? 0.13 : 0.09,
                              ),
                              borderRadius: BorderRadius.circular(
                                AppRadius.pill,
                              ),
                            ),
                            child: Text(
                              report.categoryLabel(en: s.isEnglish),
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                fontSize: 10.5,
                                fontWeight: FontWeight.w800,
                                letterSpacing: -0.1,
                                color: accent,
                              ),
                            ),
                          ),
                          if (report.hasHtml)
                            Container(
                              padding: const EdgeInsets.symmetric(
                                horizontal: 7,
                                vertical: 2,
                              ),
                              decoration: BoxDecoration(
                                border: Border.all(
                                  color: accent.withValues(alpha: 0.5),
                                  width: 1,
                                ),
                                borderRadius: BorderRadius.circular(
                                  AppRadius.pill,
                                ),
                              ),
                              child: Text(
                                'HTML',
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(
                                  fontSize: 10,
                                  fontWeight: FontWeight.w800,
                                  letterSpacing: 0.2,
                                  fontFeatures: const [
                                    FontFeature.tabularFigures(),
                                  ],
                                  color: accent,
                                ),
                              ),
                            ),
                        ],
                      ),
                      if (time.isNotEmpty)
                        Text(
                          time,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: 10.5,
                            fontWeight: FontWeight.w600,
                            fontFeatures: const [
                              FontFeature.tabularFigures(),
                            ],
                            color: muted,
                          ),
                        ),
                    ],
                  ),
                ),
                const SizedBox(height: 7),
                Text(
                  report.title.trim().isNotEmpty
                      ? report.title.trim()
                      : s.t('보고서', 'Report'),
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 14.5,
                    fontWeight: FontWeight.w700,
                    height: 1.32,
                    letterSpacing: -0.2,
                    color: fg,
                  ),
                ),
                if (report.summary.trim().isNotEmpty) ...[
                  const SizedBox(height: 4),
                  Text(
                    report.summary.trim(),
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 12.5,
                      height: 1.42,
                      color: muted,
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Chat bubble inline link card
// ---------------------------------------------------------------------------

/// Sleek clickable link card rendered in chat bubbles for inline
/// `[[report:<id>|<title>]]` markers.
///
/// Neutral doc surface with the single teal accent border, an
/// [Icons.article_outlined] glyph, the report title and a `보고서 열기` CTA.
/// Callers wire [onOpen] to push [HubBotReportViewerScreen].
class HubBotReportLinkCard extends StatelessWidget {
  const HubBotReportLinkCard({
    super.key,
    required this.reportId,
    required this.title,
    this.isDark,
    this.onOpen,
    this.openLabel,
  });

  /// Server id of the linked report document.
  final int reportId;

  /// Marker title shown as the card headline.
  final String title;

  final bool? isDark;
  final VoidCallback? onOpen;

  /// Overrides the CTA label (defaults to `보고서 열기` / `Open report`).
  final String? openLabel;

  @override
  Widget build(BuildContext context) {
    final dark = isDark ?? Theme.of(context).brightness == Brightness.dark;
    final s = AppStrings.of(context);
    final accent = _accentFor(dark);
    final surface = dark
        ? const Color(0xFF10192A)
        : const Color(0xFFF6FAF9);
    final ink = dark ? AppColors.darkText : AppColors.lightText;
    final muted = dark ? AppColors.darkMuted : AppColors.lightMuted;
    final cleanTitle = title.trim();
    final cta = (openLabel ?? s.t('보고서 열기', 'Open report')).trim();
    final headline = cleanTitle.isNotEmpty ? cleanTitle : s.t('보고서', 'Report');

    return Semantics(
      button: true,
      label: '$cta: $headline',
      child: Material(
        color: surface,
        borderRadius: BorderRadius.circular(AppRadius.md),
        clipBehavior: Clip.antiAlias,
        child: InkWell(
          key: const ValueKey('hubbot-report-link-card'),
          borderRadius: BorderRadius.circular(AppRadius.md),
          onTap: onOpen,
          child: Container(
            width: double.infinity,
            padding: const EdgeInsets.fromLTRB(12, 10, 12, 10),
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(AppRadius.md),
              border: Border.all(
                color: accent.withValues(alpha: dark ? 0.42 : 0.34),
                width: 1,
              ),
            ),
            child: Row(
              children: [
                Container(
                  width: 34,
                  height: 34,
                  decoration: BoxDecoration(
                    color: accent.withValues(alpha: dark ? 0.15 : 0.10),
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: Icon(
                    Icons.article_outlined,
                    size: 19,
                    color: accent,
                  ),
                ),
                const SizedBox(width: 10),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(
                        headline,
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 14,
                          fontWeight: FontWeight.w700,
                          height: 1.3,
                          letterSpacing: -0.2,
                          color: ink,
                        ),
                      ),
                      const SizedBox(height: 2),
                      Text(
                        cta,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w800,
                          letterSpacing: -0.1,
                          color: accent,
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(width: 8),
                Icon(Icons.chevron_right_rounded, size: 18, color: muted),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
