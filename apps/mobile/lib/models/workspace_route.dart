/// Deterministic in-app workspace fragment routes.
///
/// Supported forms:
/// - `#board?...`
/// - `#schedule?...`
/// - `#room=<id>`
/// - `#object=task:<id>` / `#object=schedule:<id>` / `#object=approval:<id>`
///
/// The parser is intentionally strict: unknown shapes, unknown query keys,
/// duplicate keys, blank values, and malformed ids all return `null`.  Invalid
/// links must never fall through and become accidental room ids.
enum WorkspaceRouteType { board, schedule, room, object }

enum WorkspaceObjectType { task, schedule, approval }

class WorkspaceRoute {
  const WorkspaceRoute._({
    required this.type,
    this.objectType,
    this.objectId,
    this.roomId,
    this.status,
    this.priority,
    this.assignee,
    this.query,
    this.sort,
    this.view,
    this.date,
    this.botId,
    this.scheduleId,
  });

  factory WorkspaceRoute.board({
    String? status,
    String? priority,
    String? assignee,
    String? query,
    String? sort,
    String? view,
  }) => WorkspaceRoute._(
    type: WorkspaceRouteType.board,
    status: _normalizeEnumValue(status, _boardStatuses),
    priority: _normalizeEnumValue(priority, _boardPriorities),
    assignee: _blankToNull(assignee),
    query: _blankToNull(query),
    sort: _normalizeEnumValue(sort, _boardSorts),
    view: _normalizeEnumValue(view, _boardViews),
  );

  factory WorkspaceRoute.schedule({
    String? date,
    String? status,
    String? botId,
    String? query,
    String? view,
    int? scheduleId,
  }) => WorkspaceRoute._(
    type: WorkspaceRouteType.schedule,
    date: _normalizeDate(date),
    status: _normalizeEnumValue(status, _scheduleStatuses),
    botId: _blankToNull(botId),
    query: _blankToNull(query),
    view: _normalizeEnumValue(view, _scheduleViews),
    scheduleId: scheduleId != null && scheduleId > 0 ? scheduleId : null,
  );

  factory WorkspaceRoute.room(String roomId) = _WorkspaceRoomRoute;

  factory WorkspaceRoute.object(WorkspaceObjectType objectType, int objectId) =
      _WorkspaceObjectRoute;

  final WorkspaceRouteType type;
  final WorkspaceObjectType? objectType;
  final int? objectId;
  final String? roomId;

  // Board filter/route fields.
  final String? status;
  final String? priority;
  final String? assignee;
  final String? query;
  final String? sort;
  final String? view;

  // Schedule filter/route fields.
  final String? date;
  final String? botId;
  final int? scheduleId;

  static const _boardStatuses = <String>{
    'all',
    'queued',
    'in_progress',
    'review',
    'done',
  };
  static const _boardPriorities = <String>{'all', 'low', 'normal', 'high'};
  static const _boardSorts = <String>{'scheduled', 'newest', 'priority', 'status'};
  static const _boardViews = <String>{'board', 'list', 'timeline'};
  static const _scheduleStatuses = <String>{
    'all',
    'pending',
    'done',
    'hold',
    'deferred',
  };
  static const _scheduleViews = <String>{'cards', 'timeline'};

  static String? _blankToNull(String? value) {
    final trimmed = value?.trim();
    return trimmed == null || trimmed.isEmpty ? null : trimmed;
  }

  static String? _normalizeEnumValue(String? value, Set<String> allowed) {
    final normalized = value?.trim().toLowerCase();
    if (normalized == null || normalized.isEmpty) return null;
    return allowed.contains(normalized) ? normalized : null;
  }

  static String? _normalizeDate(String? value) {
    final raw = value?.trim();
    if (raw == null || raw.isEmpty) return null;
    final match = RegExp(r'^(\d{4})-(\d{2})-(\d{2})$').firstMatch(raw);
    if (match == null) return null;
    final year = int.parse(match.group(1)!);
    final month = int.parse(match.group(2)!);
    final day = int.parse(match.group(3)!);
    final dt = DateTime.utc(year, month, day);
    if (dt.year != year || dt.month != month || dt.day != day) return null;
    return raw;
  }

  static bool _isValidDate(String raw) => _normalizeDate(raw) == raw;

  static int? _positiveInt(String raw) {
    if (!RegExp(r'^\d+$').hasMatch(raw)) return null;
    final value = int.tryParse(raw);
    return value != null && value > 0 ? value : null;
  }

  static Map<String, String>? _parseQuery(
    String query,
    Set<String> allowedKeys,
  ) {
    if (query.isEmpty) return null;
    final out = <String, String>{};
    for (final pair in query.split('&')) {
      if (pair.isEmpty) return null;
      final eq = pair.indexOf('=');
      if (eq <= 0) return null;
      final String key;
      final String value;
      try {
        key = Uri.decodeQueryComponent(pair.substring(0, eq));
        value = Uri.decodeQueryComponent(pair.substring(eq + 1));
      } catch (_) {
        return null;
      }
      if (!allowedKeys.contains(key) || out.containsKey(key)) return null;
      if (value.trim().isEmpty) return null;
      out[key] = value;
    }
    return out;
  }

  /// Parses a strict workspace fragment. Returns `null` for every malformed or
  /// unknown shape so callers never treat bad input as a room id.
  static WorkspaceRoute? parse(String input) {
    final fragment = input.trim();
    if (!fragment.startsWith('#') || fragment.length < 2) return null;
    if (RegExp(r'\s').hasMatch(fragment)) return null;
    final body = fragment.substring(1);
    if (body.isEmpty || body.contains('#')) return null;

    final qIndex = body.indexOf('?');
    final path = qIndex < 0 ? body : body.substring(0, qIndex);
    final rawQuery = qIndex < 0 ? null : body.substring(qIndex + 1);
    if (qIndex >= 0 && body.indexOf('?', qIndex + 1) >= 0) return null;

    if (path == 'board') {
      if (rawQuery == null) {
        return const WorkspaceRoute._(type: WorkspaceRouteType.board);
      }
      final params = _parseQuery(rawQuery, const {
        'status',
        'priority',
        'assignee',
        'q',
        'sort',
        'view',
      });
      if (params == null) return null;
      final status = params['status']?.toLowerCase();
      final priority = params['priority']?.toLowerCase();
      final sort = params['sort']?.toLowerCase();
      final view = params['view']?.toLowerCase();
      if ((status != null && !_boardStatuses.contains(status)) ||
          (priority != null && !_boardPriorities.contains(priority)) ||
          (sort != null && !_boardSorts.contains(sort)) ||
          (view != null && !_boardViews.contains(view))) {
        return null;
      }
      return WorkspaceRoute._(
        type: WorkspaceRouteType.board,
        status: status,
        priority: priority,
        assignee: params['assignee'],
        query: params['q'],
        sort: sort,
        view: view,
      );
    }

    if (path == 'schedule') {
      if (rawQuery == null) {
        return const WorkspaceRoute._(type: WorkspaceRouteType.schedule);
      }
      final params = _parseQuery(rawQuery, const {
        'date',
        'status',
        'bot',
        'q',
        'view',
        'id',
      });
      if (params == null) return null;
      final date = params['date'];
      final status = params['status']?.toLowerCase();
      final view = params['view']?.toLowerCase();
      final idRaw = params['id'];
      final scheduleId = idRaw == null ? null : _positiveInt(idRaw);
      if ((date != null && !_isValidDate(date)) ||
          (status != null && !_scheduleStatuses.contains(status)) ||
          (view != null && !_scheduleViews.contains(view)) ||
          (idRaw != null && scheduleId == null)) {
        return null;
      }
      return WorkspaceRoute._(
        type: WorkspaceRouteType.schedule,
        date: date,
        status: status,
        botId: params['bot'],
        query: params['q'],
        view: view,
        scheduleId: scheduleId,
      );
    }

    if (rawQuery != null) return null;
    if (path.startsWith('room=')) {
      final rawId = path.substring(5);
      if (rawId.isEmpty) return null;
      final String roomId;
      try {
        roomId = Uri.decodeComponent(rawId).trim();
      } catch (_) {
        return null;
      }
      if (roomId.isEmpty || roomId.contains('#') || roomId.contains('?')) {
        return null;
      }
      return WorkspaceRoute._(type: WorkspaceRouteType.room, roomId: roomId);
    }

    if (path.startsWith('object=')) {
      final rawObject = path.substring(7);
      final sep = rawObject.indexOf(':');
      if (sep <= 0 || sep != rawObject.lastIndexOf(':')) return null;
      final kind = rawObject.substring(0, sep);
      final id = _positiveInt(rawObject.substring(sep + 1));
      if (id == null) return null;
      final objectType = switch (kind) {
        'task' => WorkspaceObjectType.task,
        'schedule' => WorkspaceObjectType.schedule,
        'approval' => WorkspaceObjectType.approval,
        _ => null,
      };
      if (objectType == null) return null;
      return WorkspaceRoute._(
        type: WorkspaceRouteType.object,
        objectType: objectType,
        objectId: id,
      );
    }
    return null;
  }

  static String _encodeQueryValue(String value) =>
      Uri.encodeQueryComponent(value);

  /// Encodes a room id without unnecessarily escaping common readable room-id
  /// punctuation (`:` and `/`). Spaces and delimiters are still escaped.
  static String _encodeRoomId(String value) {
    final encoded = Uri.encodeComponent(value);
    return encoded.replaceAll('%3A', ':').replaceAll('%2F', '/');
  }

  String serialize() {
    switch (type) {
      case WorkspaceRouteType.room:
        final id = roomId;
        return id == null ? '#room=' : '#room=${_encodeRoomId(id)}';
      case WorkspaceRouteType.object:
        final kind = objectType?.name ?? 'task';
        return '#object=$kind:${objectId ?? 0}';
      case WorkspaceRouteType.board:
        final params = <String, String?>{
          'status': status,
          'priority': priority,
          'assignee': assignee,
          'q': query,
          'sort': sort,
          'view': view,
        };
        return '#board${_serializeQuery(params, const ['status', 'priority', 'assignee', 'q', 'sort', 'view'])}';
      case WorkspaceRouteType.schedule:
        final params = <String, String?>{
          'date': date,
          'status': status,
          'bot': botId,
          'q': query,
          'view': view,
          'id': scheduleId?.toString(),
        };
        return '#schedule${_serializeQuery(params, const ['date', 'status', 'bot', 'q', 'view', 'id'])}';
    }
  }

  static String _serializeQuery(
    Map<String, String?> params,
    List<String> order,
  ) {
    final parts = <String>[];
    for (final key in order) {
      final value = params[key];
      if (value == null || value.trim().isEmpty) continue;
      parts.add('$key=${_encodeQueryValue(value)}');
    }
    return parts.isEmpty ? '' : '?${parts.join('&')}';
  }

  @override
  String toString() => serialize();
}

class _WorkspaceRoomRoute extends WorkspaceRoute {
  _WorkspaceRoomRoute(String roomId)
    : super._(
        type: WorkspaceRouteType.room,
        roomId: roomId.trim().isEmpty ? null : roomId.trim(),
      );
}

class _WorkspaceObjectRoute extends WorkspaceRoute {
  _WorkspaceObjectRoute(WorkspaceObjectType objectType, int objectId)
    : super._(
        type: WorkspaceRouteType.object,
        objectType: objectType,
        objectId: objectId > 0 ? objectId : null,
      );
}
