part of '../chat_room_screen.dart';

final RegExp _kChatFenceOpenRe = RegExp(r'^```([^\s`]*)\s*$');

bool _hasFencedCodeBlock(String text) {
  if (!text.contains('```')) return false;
  final lines = text
      .replaceAll('\r\n', '\n')
      .replaceAll('\r', '\n')
      .split('\n');
  for (final line in lines) {
    if (_kChatFenceOpenRe.hasMatch(line.trim())) return true;
  }
  return false;
}

class _ChatRichSegment {
  const _ChatRichSegment.markdown(this.content)
      : isCode = false,
        language = '';

  const _ChatRichSegment.code(this.content, {this.language = ''})
      : isCode = true;

  final bool isCode;
  final String content;
  final String language;
}

List<_ChatRichSegment> _parseChatCodeSegments(String text) {
  final lines = text
      .replaceAll('\r\n', '\n')
      .replaceAll('\r', '\n')
      .split('\n');
  final segments = <_ChatRichSegment>[];
  final mdBuf = <String>[];

  void flushMarkdown() {
    while (mdBuf.isNotEmpty && mdBuf.first.trim().isEmpty) {
      mdBuf.removeAt(0);
    }
    while (mdBuf.isNotEmpty && mdBuf.last.trim().isEmpty) {
      mdBuf.removeLast();
    }
    if (mdBuf.isNotEmpty) {
      segments.add(_ChatRichSegment.markdown(mdBuf.join('\n')));
      mdBuf.clear();
    }
  }

  var i = 0;
  while (i < lines.length) {
    final fenceMatch = _kChatFenceOpenRe.firstMatch(lines[i].trim());
    if (fenceMatch != null) {
      flushMarkdown();
      final lang = (fenceMatch.group(1) ?? '').trim();
      final codeLines = <String>[];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith('```')) {
        codeLines.add(lines[i]);
        i++;
      }
      if (i < lines.length) i++;
      segments.add(_ChatRichSegment.code(codeLines.join('\n'), language: lang));
      continue;
    }
    mdBuf.add(lines[i]);
    i++;
  }
  flushMarkdown();
  return segments;
}

class _MarkdownTableSegment {
  const _MarkdownTableSegment.text(this.rawMarkdown) : table = null;
  const _MarkdownTableSegment.table(
    this.rawMarkdown, {
    required ExtractedMarkdownTable this.table,
  });

  final String rawMarkdown;
  final ExtractedMarkdownTable? table;
  bool get isTable => table != null;
}

List<_MarkdownTableSegment> _splitMarkdownTableSegments(String text) {
  final lines = text
      .replaceAll('\r\n', '\n')
      .replaceAll('\r', '\n')
      .split('\n');
  final segments = <_MarkdownTableSegment>[];
  final textBuf = <String>[];

  void flushText() {
    while (textBuf.isNotEmpty && textBuf.first.trim().isEmpty) {
      textBuf.removeAt(0);
    }
    while (textBuf.isNotEmpty && textBuf.last.trim().isEmpty) {
      textBuf.removeLast();
    }
    if (textBuf.isNotEmpty) {
      segments.add(_MarkdownTableSegment.text(textBuf.join('\n')));
      textBuf.clear();
    }
  }

  var i = 0;
  while (i < lines.length) {
    if (i + 1 < lines.length) {
      final headerCells = _parseMdTablePipeCells(lines[i]);
      final sepCells = headerCells != null
          ? _parseMdTableSeparatorCells(lines[i + 1])
          : null;
      if (headerCells != null && sepCells != null) {
        flushText();
        final colCount = math.max(headerCells.length, sepCells.length);
        final paddedHeaders = List<String>.generate(
          colCount,
          (idx) => idx < headerCells.length ? headerCells[idx] : '',
        );
        final rawTableLines = <String>[lines[i], lines[i + 1]];
        final rows = <List<String>>[];
        i += 2;
        while (i < lines.length) {
          final rowLine = lines[i];
          if (rowLine.trim().isEmpty) break;
          final cells = _parseMdTablePipeCells(rowLine);
          if (cells == null) break;
          rawTableLines.add(rowLine);
          rows.add(
            List<String>.generate(
              colCount,
              (idx) => idx < cells.length ? cells[idx] : '',
            ),
          );
          i++;
        }
        segments.add(
          _MarkdownTableSegment.table(
            rawTableLines.join('\n'),
            table: ExtractedMarkdownTable(headers: paddedHeaders, rows: rows),
          ),
        );
        continue;
      }
    }
    textBuf.add(lines[i]);
    i++;
  }
  flushText();
  return segments;
}

class _ChatMessageRichBody extends StatelessWidget {
  const _ChatMessageRichBody({
    super.key,
    required this.text,
    required this.baseStyle,
    required this.isDark,
    required this.isMine,
    this.maxLines,
    this.onOpenLink,
    required this.onExpandCode,
  });

  final String text;
  final TextStyle baseStyle;
  final bool isDark;
  final bool isMine;
  final int? maxLines;
  final void Function(String url, String? label)? onOpenLink;
  final void Function(String code, String language) onExpandCode;

  @override
  Widget build(BuildContext context) {
    final hasCode = _hasFencedCodeBlock(text);
    final hasTable = extractMarkdownTables(text).isNotEmpty;
    if (!hasCode && !hasTable) {
      return RichMessageBody(
        text: text,
        baseStyle: baseStyle,
        isDark: isDark,
        isMine: isMine,
        maxLines: maxLines,
        onOpenLink: onOpenLink,
      );
    }
    final segments = hasCode
        ? _parseChatCodeSegments(text)
        : <_ChatRichSegment>[_ChatRichSegment.markdown(text)];
    if (segments.isEmpty) return const SizedBox.shrink();

    final children = <Widget>[];
    var tableIndex = 0;
    for (final segment in segments) {
      if (segment.isCode) {
        if (children.isNotEmpty) children.add(const SizedBox(height: 8));
        children.add(
          _ExpandableCodeCard(
            code: segment.content,
            language: segment.language,
            baseStyle: baseStyle,
            isDark: isDark,
            isMine: isMine,
            onExpand: () => onExpandCode(segment.content, segment.language),
          ),
        );
      } else {
        final mdParts = _splitMarkdownTableSegments(segment.content);
        for (final part in mdParts) {
          if (children.isNotEmpty) children.add(const SizedBox(height: 8));
          if (part.isTable) {
            final idx = tableIndex++;
            children.add(
              _MarkdownTableWithCsvCard(
                tableIndex: idx,
                rawMarkdown: part.rawMarkdown,
                table: part.table!,
                baseStyle: baseStyle,
                isDark: isDark,
                isMine: isMine,
                onOpenLink: onOpenLink,
              ),
            );
          } else {
            children.add(
              RichMessageBody(
                text: part.rawMarkdown,
                baseStyle: baseStyle,
                isDark: isDark,
                isMine: isMine,
                onOpenLink: onOpenLink,
              ),
            );
          }
        }
      }
    }
    if (children.isEmpty) return const SizedBox.shrink();
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: children,
    );
  }
}

class _MarkdownTableWithCsvCard extends StatefulWidget {
  const _MarkdownTableWithCsvCard({
    required this.tableIndex,
    required this.rawMarkdown,
    required this.table,
    required this.baseStyle,
    required this.isDark,
    required this.isMine,
    this.onOpenLink,
  });

  final int tableIndex;
  final String rawMarkdown;
  final ExtractedMarkdownTable table;
  final TextStyle baseStyle;
  final bool isDark;
  final bool isMine;
  final void Function(String url, String? label)? onOpenLink;

  @override
  State<_MarkdownTableWithCsvCard> createState() =>
      _MarkdownTableWithCsvCardState();
}

class _MarkdownTableWithCsvCardState extends State<_MarkdownTableWithCsvCard> {
  bool _copied = false;
  Timer? _resetTimer;

  @override
  void dispose() {
    _resetTimer?.cancel();
    _resetTimer = null;
    super.dispose();
  }

  Future<void> _copyCsv() async {
    final csv = tableToCsv(widget.table.headers, widget.table.rows);
    await Clipboard.setData(ClipboardData(text: csv));
    if (!mounted) return;
    _resetTimer?.cancel();
    setState(() => _copied = true);
    _resetTimer = Timer(const Duration(milliseconds: 1500), () {
      if (mounted) {
        setState(() => _copied = false);
      }
    });
    final isKo = Localizations.maybeLocaleOf(context)?.languageCode == 'ko';
    ScaffoldMessenger.maybeOf(context)
      ?..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(milliseconds: 1800),
          content: Text(isKo ? 'CSV로 복사했습니다.' : 'Copied table as CSV.'),
        ),
      );
  }

  @override
  Widget build(BuildContext context) {
    final isKo = Localizations.maybeLocaleOf(context)?.languageCode == 'ko';
    final myBubbleFg = widget.isDark
        ? AppColors.myBubbleTextDark
        : AppColors.myBubbleText;
    final btnFg = widget.isMine
        ? myBubbleFg
        : (widget.isDark ? AppColors.teal : const Color(0xFF0A534D));
    final copiedFg = widget.isMine
        ? myBubbleFg
        : (widget.isDark ? AppColors.emerald : AppColors.emeraldLightText);
    final label = _copied
        ? (isKo ? 'CSV 복사됨' : 'CSV Copied')
        : (isKo ? 'CSV 복사' : 'Copy CSV');
    final tooltip = isKo ? '표를 CSV 형식으로 복사' : 'Copy table as CSV';

    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        RichMessageBody(
          text: widget.rawMarkdown,
          baseStyle: widget.baseStyle,
          isDark: widget.isDark,
          isMine: widget.isMine,
          onOpenLink: widget.onOpenLink,
        ),
        Align(
          alignment: Alignment.centerRight,
          child: Semantics(
            button: true,
            label: tooltip,
            child: Tooltip(
              message: tooltip,
              child: TextButton.icon(
                key: ValueKey('md-table-copy-csv-btn-${widget.tableIndex}'),
                style: TextButton.styleFrom(
                  foregroundColor: _copied ? copiedFg : btnFg,
                  minimumSize: const Size(48, 48),
                  visualDensity: VisualDensity.standard,
                  tapTargetSize: MaterialTapTargetSize.padded,
                  padding: const EdgeInsets.symmetric(horizontal: 10),
                ),
                onPressed: _copyCsv,
                icon: Icon(
                  _copied ? Icons.check_rounded : Icons.table_chart_outlined,
                  size: 16,
                  color: _copied ? copiedFg : btnFg,
                ),
                label: Text(
                  label,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w700,
                    color: _copied ? copiedFg : btnFg,
                  ),
                ),
              ),
            ),
          ),
        ),
      ],
    );
  }
}

class _ExpandableCodeCard extends StatefulWidget {
  const _ExpandableCodeCard({
    required this.code,
    required this.language,
    required this.baseStyle,
    required this.isDark,
    required this.isMine,
    required this.onExpand,
  });

  final String code;
  final String language;
  final TextStyle baseStyle;
  final bool isDark;
  final bool isMine;
  final VoidCallback onExpand;

  @override
  State<_ExpandableCodeCard> createState() => _ExpandableCodeCardState();
}

class _ExpandableCodeCardState extends State<_ExpandableCodeCard> {
  bool _copied = false;
  bool _prettyJsonMode = false;
  Timer? _resetTimer;

  String? get _prettyJsonText {
    if (widget.language.trim().toLowerCase() != 'json') return null;
    return tryFormatPrettyJson(widget.code);
  }

  String get _displayedCode {
    final pretty = _prettyJsonText;
    if (_prettyJsonMode && pretty != null) return pretty;
    return widget.code;
  }

  @override
  void dispose() {
    _resetTimer?.cancel();
    _resetTimer = null;
    super.dispose();
  }

  Future<void> _copyCode() async {
    await Clipboard.setData(ClipboardData(text: _displayedCode));
    if (!mounted) return;
    _resetTimer?.cancel();
    setState(() => _copied = true);
    _resetTimer = Timer(const Duration(milliseconds: 1500), () {
      if (mounted) {
        setState(() => _copied = false);
      }
    });
    final isKo = Localizations.maybeLocaleOf(context)?.languageCode == 'ko';
    ScaffoldMessenger.maybeOf(context)
      ?..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(milliseconds: 1600),
          content: Text(isKo ? '복사됨' : 'Copied'),
        ),
      );
  }

  @override
  Widget build(BuildContext context) {
    final myBubbleFg = widget.isDark
        ? AppColors.myBubbleTextDark
        : AppColors.myBubbleText;
    final bg = widget.isMine
        ? (widget.isDark
              ? Colors.white.withValues(alpha: 0.12)
              : Colors.black.withValues(alpha: 0.08))
        : (widget.isDark ? const Color(0xFF0E1520) : const Color(0xFFF1F5F9));
    final codeFg = widget.isMine
        ? myBubbleFg
        : (widget.isDark ? AppColors.darkText : AppColors.lightText);
    final headerFg = widget.isMine
        ? myBubbleFg
        : (widget.isDark ? AppColors.darkSoft : AppColors.slateLightText);
    final accentFg = widget.isMine
        ? myBubbleFg
        : (widget.isDark ? AppColors.teal : const Color(0xFF0A534D));
    final border = codeFg.withValues(alpha: 0.16);
    final copiedColor = widget.isMine
        ? myBubbleFg
        : (widget.isDark ? AppColors.emerald : AppColors.emeraldLightText);
    final isKo = Localizations.maybeLocaleOf(context)?.languageCode == 'ko';
    final copyTooltip = _copied
        ? (isKo ? '복사됨' : 'Copied')
        : (isKo ? '코드 복사' : 'Copy code');
    final expandTooltip = isKo ? '전체 화면으로 코드 보기' : 'Expand code';
    final prettyJson = _prettyJsonText;
    final canPrettyJson = prettyJson != null;
    final prettyLabel = _prettyJsonMode
        ? (isKo ? '원본 JSON' : 'Raw JSON')
        : 'Pretty JSON';
    final prettyTooltip = _prettyJsonMode
        ? (isKo ? '원본 JSON 보기' : 'Show raw JSON')
        : (isKo ? 'JSON 보기 좋게 정렬' : 'Format JSON with indentation');

    return Container(
      width: double.infinity,
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: border, width: 0.8),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Container(
            padding: const EdgeInsets.fromLTRB(10, 0, 2, 0),
            decoration: BoxDecoration(
              border: Border(
                bottom: BorderSide(
                  color: codeFg.withValues(alpha: 0.12),
                  width: 0.7,
                ),
              ),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              mainAxisSize: MainAxisSize.min,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        widget.language.isNotEmpty ? widget.language : 'code',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: widget.baseStyle.copyWith(
                          fontSize: 11,
                          fontWeight: FontWeight.w700,
                          color: headerFg,
                        ),
                      ),
                    ),
                    Semantics(
                      button: true,
                      label: copyTooltip,
                      child: IconButton(
                        key: const ValueKey('code-block-copy-btn'),
                        tooltip: copyTooltip,
                        visualDensity: VisualDensity.standard,
                        constraints: const BoxConstraints(
                          minWidth: 48,
                          minHeight: 48,
                        ),
                        style: IconButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          tapTargetSize: MaterialTapTargetSize.padded,
                        ),
                        icon: Icon(
                          _copied ? Icons.check_rounded : Icons.copy_rounded,
                          size: 16,
                          color: _copied ? copiedColor : headerFg,
                        ),
                        onPressed: _copyCode,
                      ),
                    ),
                    Semantics(
                      button: true,
                      label: expandTooltip,
                      child: IconButton(
                        key: const ValueKey('code-artifact-expand-btn'),
                        tooltip: expandTooltip,
                        visualDensity: VisualDensity.standard,
                        constraints: const BoxConstraints(
                          minWidth: 48,
                          minHeight: 48,
                        ),
                        style: IconButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          tapTargetSize: MaterialTapTargetSize.padded,
                        ),
                        icon: Icon(
                          Icons.open_in_full_rounded,
                          size: 16,
                          color: headerFg,
                        ),
                        onPressed: widget.onExpand,
                      ),
                    ),
                  ],
                ),
                if (canPrettyJson)
                  Align(
                    alignment: Alignment.centerLeft,
                    child: Semantics(
                      button: true,
                      toggled: _prettyJsonMode,
                      label: prettyTooltip,
                      child: Tooltip(
                        message: prettyTooltip,
                        child: TextButton.icon(
                          key: const ValueKey('code-pretty-json-btn'),
                          style: TextButton.styleFrom(
                            foregroundColor: accentFg,
                            minimumSize: const Size(48, 48),
                            visualDensity: VisualDensity.standard,
                            tapTargetSize: MaterialTapTargetSize.padded,
                            padding: const EdgeInsets.symmetric(horizontal: 6),
                          ),
                          onPressed: () => setState(
                            () => _prettyJsonMode = !_prettyJsonMode,
                          ),
                          icon: Icon(
                            _prettyJsonMode
                                ? Icons.compress_rounded
                                : Icons.data_object_rounded,
                            size: 15,
                            color: accentFg,
                          ),
                          label: Text(
                            prettyLabel,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 12,
                              fontWeight: FontWeight.w700,
                              color: accentFg,
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
              ],
            ),
          ),
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.fromLTRB(10, 8, 10, 10),
            child: Text(
              _displayedCode,
              style: widget.baseStyle.copyWith(
                fontFamily: 'monospace',
                fontSize: (widget.baseStyle.fontSize ?? 13.5) - 1.2,
                height: 1.4,
                color: codeFg,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _CodeArtifactSheet extends StatefulWidget {
  const _CodeArtifactSheet({
    required this.controller,
    required this.code,
    required this.language,
  });

  final HubController controller;
  final String code;
  final String language;

  @override
  State<_CodeArtifactSheet> createState() => _CodeArtifactSheetState();
}

class _CodeArtifactSheetState extends State<_CodeArtifactSheet> {
  final ScrollController _verticalCtrl = ScrollController();
  final ScrollController _horizontalCtrl = ScrollController();
  bool _lineWrap = false;
  bool _copied = false;
  Timer? _copiedTimer;

  @override
  void dispose() {
    _copiedTimer?.cancel();
    _verticalCtrl.dispose();
    _horizontalCtrl.dispose();
    super.dispose();
  }

  Future<void> _copyCode(AppStrings s) async {
    await Clipboard.setData(ClipboardData(text: widget.code));
    if (!mounted) return;
    _copiedTimer?.cancel();
    setState(() => _copied = true);
    _copiedTimer = Timer(const Duration(milliseconds: 1600), () {
      if (mounted) setState(() => _copied = false);
    });
    ScaffoldMessenger.maybeOf(context)
      ?..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(s.t('코드를 복사했습니다.', 'Code copied.')),
        ),
      );
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final accentFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final primaryBg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final primaryFg = isDark ? AppColors.darkBg : Colors.white;
    final titleColor = isDark ? AppColors.darkText : AppColors.lightText;
    final subColor = isDark ? AppColors.darkSoft : AppColors.slateLightText;
    final codeBg = isDark ? AppColors.darkBg : const Color(0xFFF8FAFC);
    final codeBorder = isDark ? AppColors.darkBorder : AppColors.lightBorder;
    final badgeBg = isDark ? AppColors.darkCard : AppColors.lightBg;
    final chipSelectedBg =
        isDark ? AppColors.primaryBg : const Color(0xFFD8F3EE);
    final chipSelectedFg =
        isDark ? AppColors.primaryText : const Color(0xFF0A4F48);
    final chipUnselectedBg = isDark ? AppColors.darkCard : AppColors.lightCard;
    final chipUnselectedFg = isDark ? AppColors.darkSoft : AppColors.lightText;

    final normalizedCode = widget.code
        .replaceAll('\r\n', '\n')
        .replaceAll('\r', '\n');
    final lines = normalizedCode.isEmpty
        ? const ['']
        : normalizedCode.split('\n');
    final lineCount = lines.length;
    final langLabel = widget.language.trim().isNotEmpty
        ? widget.language.trim()
        : s.t('코드', 'code');
    final lineCountLabel = s.t(
      '$lineCount줄',
      '$lineCount ${lineCount == 1 ? 'line' : 'lines'}',
    );
    final digits = lineCount.toString().length.clamp(2, 6);
    final textScaler = MediaQuery.textScalerOf(context);
    final gutterWidth = textScaler.scale(digits * 9.0 + 10.0);

    final monoCodeStyle = TextStyle(
      fontFamily: 'monospace',
      fontSize: 13,
      height: 1.5,
      color: titleColor,
    );
    final monoLineNumStyle = TextStyle(
      fontFamily: 'monospace',
      fontSize: 13,
      height: 1.5,
      fontFeatures: const [FontFeature.tabularFigures()],
      color: subColor,
    );
    final lineNumbersText = List<String>.generate(
      lineCount,
      (i) => '${i + 1}',
    ).join('\n');

    final wrapTooltip = _lineWrap
        ? s.t('가로 스크롤로 전환', 'Switch to horizontal scroll')
        : s.t('줄바꿈 켜기', 'Enable line wrap');
    final copyLabel = _copied
        ? s.t('복사됨', 'Copied')
        : s.t('코드 복사', 'Copy code');

    return LayoutBuilder(
      builder: (ctx, constraints) {
        final targetHeight = math.min(
          constraints.maxHeight,
          MediaQuery.sizeOf(ctx).height * 0.9,
        );
        return SizedBox(
          key: const ValueKey('code-artifact-sheet'),
          height: targetHeight,
          child: AppSheetSafeArea(
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    Icon(Icons.code_rounded, size: 20, color: accentFg),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        langLabel,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 17,
                          fontWeight: FontWeight.w700,
                          color: titleColor,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Container(
                      key: const ValueKey('code-artifact-line-count'),
                      padding: const EdgeInsets.symmetric(
                        horizontal: 9,
                        vertical: 4,
                      ),
                      decoration: BoxDecoration(
                        color: badgeBg,
                        borderRadius: BorderRadius.circular(999),
                        border: Border.all(color: codeBorder),
                      ),
                      child: Text(
                        lineCountLabel,
                        style: TextStyle(
                          fontSize: 11.5,
                          fontWeight: FontWeight.w700,
                          fontFeatures: const [FontFeature.tabularFigures()],
                          color: subColor,
                        ),
                      ),
                    ),
                    const SizedBox(width: 4),
                    Semantics(
                      button: true,
                      label: s.t('닫기', 'Close'),
                      child: IconButton(
                        key: const ValueKey('code-artifact-close-btn'),
                        tooltip: s.t('닫기', 'Close'),
                        visualDensity: VisualDensity.standard,
                        constraints: const BoxConstraints(
                          minWidth: 48,
                          minHeight: 48,
                        ),
                        style: IconButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          tapTargetSize: MaterialTapTargetSize.padded,
                        ),
                        icon: const Icon(Icons.close_rounded),
                        onPressed: () => Navigator.of(context).pop(),
                      ),
                    ),
                  ],
                ),
                const Divider(height: 1),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    ConstrainedBox(
                      constraints: const BoxConstraints(minHeight: 48),
                      child: Semantics(
                        button: true,
                        selected: _lineWrap,
                        label: wrapTooltip,
                        child: Tooltip(
                          message: wrapTooltip,
                          child: ChoiceChip(
                            key: const ValueKey('code-artifact-wrap-toggle'),
                            selected: _lineWrap,
                            showCheckmark: false,
                            visualDensity: VisualDensity.standard,
                            materialTapTargetSize: MaterialTapTargetSize.padded,
                            padding: const EdgeInsets.symmetric(
                              horizontal: 10,
                              vertical: 8,
                            ),
                            backgroundColor: chipUnselectedBg,
                            selectedColor: chipSelectedBg,
                            side: BorderSide(
                              color: _lineWrap ? accentFg : codeBorder,
                              width: _lineWrap ? 1.2 : 0.9,
                            ),
                            avatar: Icon(
                              _lineWrap
                                  ? Icons.wrap_text_rounded
                                  : Icons.swap_horiz_rounded,
                              size: 16,
                              color: _lineWrap
                                  ? chipSelectedFg
                                  : chipUnselectedFg,
                            ),
                            label: Text(
                              _lineWrap
                                  ? s.t('줄바꿈 켜짐', 'Wrap: On')
                                  : s.t('가로 스크롤', 'Wrap: Off'),
                              style: TextStyle(
                                fontSize: 12.5,
                                fontWeight: FontWeight.w700,
                                color: _lineWrap
                                    ? chipSelectedFg
                                    : chipUnselectedFg,
                              ),
                            ),
                            onSelected: (_) =>
                                setState(() => _lineWrap = !_lineWrap),
                          ),
                        ),
                      ),
                    ),
                    Semantics(
                      button: true,
                      label: copyLabel,
                      child: Tooltip(
                        message: copyLabel,
                        child: FilledButton.icon(
                          key: const ValueKey('code-artifact-copy-btn'),
                          style: FilledButton.styleFrom(
                            minimumSize: const Size(48, 48),
                            visualDensity: VisualDensity.standard,
                            tapTargetSize: MaterialTapTargetSize.padded,
                            backgroundColor: primaryBg,
                            foregroundColor: primaryFg,
                          ),
                          onPressed: () => unawaited(_copyCode(s)),
                          icon: Icon(
                            _copied ? Icons.check_rounded : Icons.copy_rounded,
                            size: 16,
                          ),
                          label: Text(copyLabel),
                        ),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 10),
                Expanded(
                  child: Container(
                    decoration: BoxDecoration(
                      color: codeBg,
                      borderRadius: BorderRadius.circular(12),
                      border: Border.all(color: codeBorder),
                    ),
                    clipBehavior: Clip.antiAlias,
                    child: _lineWrap
                        ? ListView.builder(
                            key: const ValueKey('code-artifact-wrapped-list'),
                            controller: _verticalCtrl,
                            padding: const EdgeInsets.all(12),
                            itemCount: lineCount,
                            itemBuilder: (_, idx) {
                              return Row(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  ExcludeSemantics(
                                    child: Container(
                                      width: gutterWidth,
                                      padding: const EdgeInsets.only(right: 10),
                                      margin: const EdgeInsets.only(right: 10),
                                      decoration: BoxDecoration(
                                        border: Border(
                                          right: BorderSide(color: codeBorder),
                                        ),
                                      ),
                                      child: Text(
                                        '${idx + 1}',
                                        textAlign: TextAlign.right,
                                        style: monoLineNumStyle,
                                      ),
                                    ),
                                  ),
                                  Expanded(
                                    child: SelectableText(
                                      lines[idx].isEmpty ? ' ' : lines[idx],
                                      style: monoCodeStyle,
                                    ),
                                  ),
                                ],
                              );
                            },
                          )
                        : SingleChildScrollView(
                            controller: _verticalCtrl,
                            padding: const EdgeInsets.all(12),
                            child: Row(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                ExcludeSemantics(
                                  child: Container(
                                    key: const ValueKey(
                                      'code-artifact-line-numbers',
                                    ),
                                    padding: const EdgeInsets.only(right: 12),
                                    margin: const EdgeInsets.only(right: 12),
                                    decoration: BoxDecoration(
                                      border: Border(
                                        right: BorderSide(color: codeBorder),
                                      ),
                                    ),
                                    child: Text(
                                      lineNumbersText,
                                      textAlign: TextAlign.right,
                                      style: monoLineNumStyle,
                                    ),
                                  ),
                                ),
                                Expanded(
                                  child: SingleChildScrollView(
                                    key: const ValueKey(
                                      'code-artifact-horizontal-scroll',
                                    ),
                                    controller: _horizontalCtrl,
                                    scrollDirection: Axis.horizontal,
                                    child: SelectableText(
                                      normalizedCode,
                                      key: const ValueKey(
                                        'code-artifact-selectable-code',
                                      ),
                                      style: monoCodeStyle,
                                    ),
                                  ),
                                ),
                              ],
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
  }
}

class _MarkdownReaderSheet extends StatefulWidget {
  const _MarkdownReaderSheet({
    required this.controller,
    required this.sender,
    required this.timeLabel,
    required this.text,
    required this.onOpenLink,
    required this.onExpandCode,
  });

  final HubController controller;
  final String sender;
  final String timeLabel;
  final String text;
  final void Function(String url, String? label) onOpenLink;
  final void Function(String code, String language) onExpandCode;

  @override
  State<_MarkdownReaderSheet> createState() => _MarkdownReaderSheetState();
}

class _MarkdownReaderSheetState extends State<_MarkdownReaderSheet> {
  final ScrollController _scrollCtrl = ScrollController();
  bool _copied = false;
  Timer? _copiedTimer;

  @override
  void dispose() {
    _copiedTimer?.cancel();
    _scrollCtrl.dispose();
    super.dispose();
  }

  Future<void> _copyText(AppStrings s) async {
    await Clipboard.setData(ClipboardData(text: widget.text));
    if (!mounted) return;
    _copiedTimer?.cancel();
    setState(() => _copied = true);
    _copiedTimer = Timer(const Duration(milliseconds: 1600), () {
      if (mounted) setState(() => _copied = false);
    });
    ScaffoldMessenger.maybeOf(context)
      ?..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(s.t('복사되었습니다.', 'Copied.')),
        ),
      );
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final accentFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final titleColor = isDark ? AppColors.darkText : AppColors.lightText;
    final subColor = isDark ? AppColors.darkSoft : AppColors.slateLightText;
    final copiedColor = isDark ? AppColors.emerald : AppColors.emeraldLightText;
    final copyTooltip = _copied
        ? s.t('복사됨', 'Copied')
        : s.t('전체 복사', 'Copy all');

    return LayoutBuilder(
      builder: (ctx, constraints) {
        final targetHeight = math.min(
          constraints.maxHeight,
          MediaQuery.sizeOf(ctx).height * 0.9,
        );
        return SizedBox(
          key: const ValueKey('markdown-reader-sheet'),
          height: targetHeight,
          child: AppSheetSafeArea(
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    Icon(
                      Icons.chrome_reader_mode_outlined,
                      size: 20,
                      color: accentFg,
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            widget.sender,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 16,
                              fontWeight: FontWeight.w700,
                              color: titleColor,
                            ),
                          ),
                          if (widget.timeLabel.isNotEmpty)
                            Text(
                              widget.timeLabel,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                fontSize: 11.5,
                                fontFeatures: const [
                                  FontFeature.tabularFigures(),
                                ],
                                color: subColor,
                              ),
                            ),
                        ],
                      ),
                    ),
                    Semantics(
                      button: true,
                      label: copyTooltip,
                      child: IconButton(
                        key: const ValueKey('markdown-reader-copy-btn'),
                        tooltip: copyTooltip,
                        visualDensity: VisualDensity.standard,
                        constraints: const BoxConstraints(
                          minWidth: 48,
                          minHeight: 48,
                        ),
                        style: IconButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          tapTargetSize: MaterialTapTargetSize.padded,
                        ),
                        icon: Icon(
                          _copied ? Icons.check_rounded : Icons.copy_rounded,
                          size: 20,
                          color: _copied ? copiedColor : accentFg,
                        ),
                        onPressed: () => unawaited(_copyText(s)),
                      ),
                    ),
                    Semantics(
                      button: true,
                      label: s.t('닫기', 'Close'),
                      child: IconButton(
                        key: const ValueKey('markdown-reader-close-btn'),
                        tooltip: s.t('닫기', 'Close'),
                        visualDensity: VisualDensity.standard,
                        constraints: const BoxConstraints(
                          minWidth: 48,
                          minHeight: 48,
                        ),
                        style: IconButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          tapTargetSize: MaterialTapTargetSize.padded,
                        ),
                        icon: const Icon(Icons.close_rounded),
                        onPressed: () => Navigator.of(context).pop(),
                      ),
                    ),
                  ],
                ),
                const Divider(height: 1),
                Expanded(
                  child: SelectionArea(
                    child: SingleChildScrollView(
                      controller: _scrollCtrl,
                      padding: const EdgeInsets.fromLTRB(4, 14, 4, 24),
                      child: SizedBox(
                        width: double.infinity,
                        child: _ChatMessageRichBody(
                          key: const ValueKey('markdown-reader-body'),
                          text: widget.text,
                          baseStyle: TextStyle(
                            fontSize: 15,
                            height: 1.6,
                            color: titleColor,
                          ),
                          isDark: isDark,
                          isMine: false,
                          onOpenLink: widget.onOpenLink,
                          onExpandCode: widget.onExpandCode,
                        ),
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
  }
}

class _ChatSkeletonList extends StatefulWidget {
  const _ChatSkeletonList({
    super.key,
    required this.isDark,
    required this.semanticLabel,
  });

  final bool isDark;
  final String semanticLabel;

  @override
  State<_ChatSkeletonList> createState() => _ChatSkeletonListState();
}

class _ChatSkeletonListState extends State<_ChatSkeletonList>
    with SingleTickerProviderStateMixin {
  late final AnimationController _controller;

  @override
  void initState() {
    super.initState();
    _controller = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 1100),
      value: 0.5,
    );
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final disableAnimations = MediaQuery.disableAnimationsOf(context);
    if (disableAnimations) {
      if (_controller.isAnimating) {
        _controller.stop();
      }
      _controller.value = 0.5;
    } else if (!_controller.isAnimating) {
      _controller.repeat(reverse: true);
    }
  }

  @override
  void dispose() {
    _controller.stop();
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final baseColor = widget.isDark
        ? AppColors.darkCard
        : AppColors.lightCard;
    final barColor = widget.isDark
        ? AppColors.darkBorder
        : AppColors.lightBorder;

    return Semantics(
      label: widget.semanticLabel,
      child: AnimatedBuilder(
        animation: _controller,
        builder: (context, _) {
          final opacity = 0.45 + (_controller.value * 0.40);
          return Opacity(
            opacity: opacity,
            child: ListView(
              physics: const NeverScrollableScrollPhysics(),
              padding: const EdgeInsets.fromLTRB(12, 14, 12, 14),
              children: [
                for (var i = 0; i < 6; i++)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 12),
                    child: LayoutBuilder(
                      builder: (context, constraints) {
                        final isRight = i.isOdd;
                        final maxBubbleWidth = (constraints.maxWidth * 0.66)
                            .clamp(80.0, 320.0);
                        final bubbleWidth = maxBubbleWidth *
                            (i % 3 == 0
                                ? 0.92
                                : i % 3 == 1
                                ? 0.68
                                : 0.80);
                        return Row(
                          mainAxisAlignment: isRight
                              ? MainAxisAlignment.end
                              : MainAxisAlignment.start,
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            if (!isRight) ...[
                              Container(
                                width: 34,
                                height: 34,
                                decoration: BoxDecoration(
                                  color: barColor,
                                  borderRadius: BorderRadius.circular(
                                    AppRadius.avatar(34),
                                  ),
                                ),
                              ),
                              const SizedBox(width: 8),
                            ],
                            Container(
                              width: bubbleWidth,
                              padding: const EdgeInsets.all(12),
                              decoration: BoxDecoration(
                                color: baseColor,
                                borderRadius: const BorderRadius.all(
                                  _kBubbleRadius,
                                ),
                                border: Border.all(color: barColor, width: 0.8),
                              ),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  Container(
                                    height: 10,
                                    width: bubbleWidth * 0.72,
                                    decoration: BoxDecoration(
                                      color: barColor,
                                      borderRadius: BorderRadius.circular(
                                        AppRadius.xs,
                                      ),
                                    ),
                                  ),
                                  const SizedBox(height: 8),
                                  Container(
                                    height: 10,
                                    width: bubbleWidth * 0.46,
                                    decoration: BoxDecoration(
                                      color: barColor,
                                      borderRadius: BorderRadius.circular(
                                        AppRadius.xs,
                                      ),
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ],
                        );
                      },
                    ),
                  ),
              ],
            ),
          );
        },
      ),
    );
  }
}
