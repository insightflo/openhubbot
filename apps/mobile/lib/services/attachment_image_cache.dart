import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

typedef AttachmentImageDownloader =
    Future<Uint8List> Function(Uri uri, Map<String, String> headers);

/// Small, dependency-free file cache for inline chat attachment images.
///
/// Entries are keyed by `(hubScope, attachmentId)` instead of the token-bearing
/// attachment URL, so rotating a hub token never invalidates downloaded bytes
/// and cached files never contain credentials in their path. The cache is
/// hub-scoped and its directory can be injected for tests; all IO failures are
/// swallowed so callers can always fall back to `Image.network`.
class AttachmentImageCache {
  AttachmentImageCache({
    Directory? directory,
    Future<Directory?> Function()? directoryProvider,
    AttachmentImageDownloader? downloader,
    this.maxBytes = 50 * 1024 * 1024,
    bool? enabled,
  }) : _directory = directory,
       _directoryProvider = directoryProvider,
       _downloader = downloader,
       _enabled = enabled ?? (directory != null || !_isFlutterTest);

  /// App-wide cache used by the chat timeline. Automatically disabled under
  /// `flutter test` so widget tests never touch real files or HTTP.
  static final AttachmentImageCache instance = AttachmentImageCache();

  static bool get _isFlutterTest =>
      Platform.environment.containsKey('FLUTTER_TEST');

  final Directory? _directory;
  final Future<Directory?> Function()? _directoryProvider;
  final AttachmentImageDownloader? _downloader;
  final int maxBytes;
  final bool _enabled;

  final Map<String, Future<Uint8List?>> _inFlight =
      <String, Future<Uint8List?>>{};
  String? _activeScope;
  int _tempCounter = 0;

  /// Stable, credential-free hash used as a directory/file name component.
  static String _stableHash(String value) {
    final bytes = utf8.encode(value);
    var h1 = 0x811c9dc5;
    var h2 = 0x9e3779b9;
    for (final byte in bytes) {
      h1 = ((h1 ^ byte) * 0x01000193) & 0xFFFFFFFF;
      h2 = ((h2 + byte) * 0x85ebca6b) & 0xFFFFFFFF;
      h2 = (h2 ^ (h2 >> 13)) & 0xFFFFFFFF;
    }
    return h1.toRadixString(16).padLeft(8, '0') +
        h2.toRadixString(16).padLeft(8, '0');
  }

  static String _scopeKey(String hubScope) => _stableHash(hubScope);
  static String _fileKey(String attachmentId) =>
      '${_stableHash(attachmentId)}.att';

  Future<Directory?> _resolveRoot() async {
    if (!_enabled) return null;
    try {
      Directory? root;
      if (_directory != null) {
        root = _directory;
      } else if (_directoryProvider != null) {
        root = await _directoryProvider();
      } else {
        root = Directory(
          '${Directory.systemTemp.path}${Platform.pathSeparator}'
          'peers_bridge_attachment_cache',
        );
      }
      if (root == null) return null;
      if (!await root.exists()) await root.create(recursive: true);
      return root;
    } catch (_) {
      return null;
    }
  }

  Future<Directory?> _resolveScopeDir(String hubScope) async {
    final root = await _resolveRoot();
    if (root == null) return null;
    try {
      final dir = Directory(
        '${root.path}${Platform.pathSeparator}${_scopeKey(hubScope)}',
      );
      if (!await dir.exists()) await dir.create(recursive: true);
      return dir;
    } catch (_) {
      return null;
    }
  }

  /// Best-effort cache file lookup for a hub-scoped attachment id.
  Future<File?> fileFor({
    required String hubScope,
    required String attachmentId,
  }) async {
    if (!_enabled) return null;
    try {
      final dir = await _resolveScopeDir(hubScope);
      if (dir == null) return null;
      final file = File(
        '${dir.path}${Platform.pathSeparator}${_fileKey(attachmentId)}',
      );
      if (!await file.exists()) return null;
      final length = await file.length();
      if (length <= 0) return null;
      return file;
    } catch (_) {
      return null;
    }
  }

  /// Returns cached bytes for `(hubScope, attachmentId)` or downloads them
  /// once (concurrent callers share the same in-flight future), writes them
  /// atomically to disk, prunes old entries, and returns the bytes.
  ///
  /// Returns `null` when caching is unavailable or when the download failed;
  /// callers should then render with the regular `Image.network` path.
  Future<Uint8List?> load({
    required String hubScope,
    required String attachmentId,
    required Uri uri,
    Map<String, String> headers = const <String, String>{},
    Future<Uint8List> Function()? fetcher,
  }) {
    if (!_enabled) return Future<Uint8List?>.value(null);
    final key = '$hubScope\u0000$attachmentId';
    final inFlight = _inFlight[key];
    if (inFlight != null) return inFlight;
    late final Future<Uint8List?> future;
    future = _loadInternal(
      hubScope: hubScope,
      attachmentId: attachmentId,
      uri: uri,
      headers: headers,
      fetcher: fetcher,
    ).whenComplete(() {
      if (identical(_inFlight[key], future)) {
        _inFlight.remove(key);
      }
    });
    _inFlight[key] = future;
    return future;
  }

  Future<Uint8List?> get({
    required String hubScope,
    required String attachmentId,
    required Uri uri,
    Map<String, String> headers = const <String, String>{},
    Future<Uint8List> Function()? fetcher,
  }) => load(
    hubScope: hubScope,
    attachmentId: attachmentId,
    uri: uri,
    headers: headers,
    fetcher: fetcher,
  );

  Future<Uint8List?> getOrFetch({
    required String hubScope,
    required String attachmentId,
    required Uri uri,
    Map<String, String> headers = const <String, String>{},
    Future<Uint8List> Function()? fetcher,
  }) => load(
    hubScope: hubScope,
    attachmentId: attachmentId,
    uri: uri,
    headers: headers,
    fetcher: fetcher,
  );

  Future<Uint8List?> _loadInternal({
    required String hubScope,
    required String attachmentId,
    required Uri uri,
    required Map<String, String> headers,
    Future<Uint8List> Function()? fetcher,
  }) async {
    File? file;
    try {
      final dir = await _resolveScopeDir(hubScope);
      if (dir != null) {
        file = File(
          '${dir.path}${Platform.pathSeparator}${_fileKey(attachmentId)}',
        );
        if (await file.exists()) {
          final cached = await file.readAsBytes();
          if (cached.isNotEmpty) return cached;
          // Empty/partial leftover: remove it and fetch a fresh copy.
          try {
            await file.delete();
          } catch (_) {}
        }
      }
    } catch (_) {
      file = null;
    }

    Uint8List bytes;
    try {
      if (fetcher != null) {
        bytes = await fetcher();
      } else if (_downloader != null) {
        bytes = await _downloader(uri, headers);
      } else {
        bytes = await _downloadWithHttpClient(uri, headers);
      }
    } catch (_) {
      // Never cache partial/error responses and never throw into the UI.
      return null;
    }
    if (bytes.isEmpty) return null;
    if (file != null && bytes.length <= maxBytes) {
      await _writeAtomically(file, bytes);
      final root = await _resolveRoot();
      if (root != null) await _prune(root);
    }
    return bytes;
  }

  Future<void> _writeAtomically(File target, Uint8List bytes) async {
    File? temp;
    try {
      final dir = target.parent;
      if (!await dir.exists()) await dir.create(recursive: true);
      final suffix =
          '$pid-${DateTime.now().microsecondsSinceEpoch}-${_tempCounter++}';
      temp = File(
        '${dir.path}${Platform.pathSeparator}'
        '.${target.uri.pathSegments.last}.$suffix.tmp',
      );
      await temp.writeAsBytes(bytes, flush: true);
      try {
        await temp.rename(target.path);
      } catch (_) {
        // Windows/older filesystems may refuse to overwrite; retry after
        // removing the stale destination while keeping content only in temp.
        try {
          if (await target.exists()) await target.delete();
        } catch (_) {}
        await temp.rename(target.path);
      }
      temp = null;
    } catch (_) {
      // Swallow IO failures: the bytes still render from memory.
    } finally {
      if (temp != null) {
        try {
          if (await temp.exists()) await temp.delete();
        } catch (_) {}
      }
    }
  }

  Future<Uint8List> _downloadWithHttpClient(
    Uri uri,
    Map<String, String> headers,
  ) async {
    final client = HttpClient()
      ..autoUncompress = true
      ..connectionTimeout = const Duration(seconds: 15);
    try {
      final request = await client.getUrl(uri);
      headers.forEach((name, value) {
        if (name.trim().isNotEmpty && value.trim().isNotEmpty) {
          request.headers.set(name, value);
        }
      });
      final response = await request.close();
      if (response.statusCode < 200 || response.statusCode >= 300) {
        await response.drain<void>().catchError((_) {});
        throw HttpException('Attachment image request failed', uri: uri);
      }
      final builder = BytesBuilder(copy: false);
      await for (final chunk in response) {
        builder.add(chunk);
      }
      return builder.takeBytes();
    } finally {
      client.close(force: true);
    }
  }

  /// Deletes the oldest cached files until total `.att` bytes are <= [maxBytes].
  Future<void> prune() async {
    final root = await _resolveRoot();
    if (root == null) return;
    await _prune(root);
  }

  Future<void> _prune(Directory root) async {
    try {
      if (!await root.exists()) return;
      final entries = <({File file, int size, DateTime modified})>[];
      var total = 0;
      await for (final entity in root.list(recursive: true, followLinks: false)) {
        if (entity is! File) continue;
        final name = entity.path.toLowerCase();
        if (!name.endsWith('.att')) continue;
        try {
          final stat = await entity.stat();
          if (stat.size <= 0) continue;
          total += stat.size;
          entries.add((file: entity, size: stat.size, modified: stat.modified));
        } catch (_) {}
      }
      if (total <= maxBytes) return;
      entries.sort((a, b) => a.modified.compareTo(b.modified));
      for (final entry in entries) {
        if (total <= maxBytes) break;
        try {
          await entry.file.delete();
          total -= entry.size;
        } catch (_) {}
      }
    } catch (_) {}
  }

  /// Deletes all cached files (used on logout).
  Future<void> clear() async {
    if (!_enabled) return;
    try {
      final root = await _resolveRoot();
      if (root == null) return;
      if (await root.exists()) {
        await root.delete(recursive: true);
      }
      await root.create(recursive: true);
    } catch (_) {}
  }

  /// Deletes only entries belonging to [hubScope] (used on hub switch).
  Future<void> clearScope(String hubScope) async {
    if (!_enabled) return;
    try {
      final root = await _resolveRoot();
      if (root == null) return;
      final dir = Directory(
        '${root.path}${Platform.pathSeparator}${_scopeKey(hubScope)}',
      );
      if (await dir.exists()) {
        await dir.delete(recursive: true);
      }
    } catch (_) {}
  }

  /// Tracks the active hub scope, clearing the previous hub's cached files.
  Future<void> activateScope(String? hubScope) async {
    if (!_enabled) return;
    final previous = _activeScope;
    if (previous == hubScope) return;
    _activeScope = hubScope;
    if (previous != null) {
      await clearScope(previous);
    }
  }

  /// Releases the active scope and clears its cached files (logout/disconnect).
  Future<void> releaseScope() async {
    if (!_enabled) return;
    final previous = _activeScope;
    _activeScope = null;
    if (previous != null) {
      await clearScope(previous);
    }
  }
}
