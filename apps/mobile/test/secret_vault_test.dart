import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/secret_vault_sheet.dart';
import 'package:peers_bridge_mobile/services/demo_hub_client.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';
import 'package:peers_bridge_mobile/widgets/approval_form_widget.dart';

const Map<String, String> _jsonHeaders = {
  'content-type': 'application/json; charset=utf-8',
};

http.Response _jsonResponse(Object data, [int status = 200]) =>
    http.Response(jsonEncode(data), status, headers: _jsonHeaders);

String? _headerValue(http.Request req, String name) {
  for (final entry in req.headers.entries) {
    if (entry.key.toLowerCase() == name.toLowerCase()) return entry.value;
  }
  return null;
}

Map<String, dynamic> _secretApprovalJson({
  int id = 43,
  String status = 'pending',
  Map<String, dynamic>? answers,
  bool withLease = false,
  Map<String, dynamic>? fieldOverride,
}) => <String, dynamic>{
  'id': id,
  'requester_id': 'scout',
  'requester_alias': 'Scout',
  'target_human_id': 'me',
  'source_room_id': 'grp:launch',
  'source_room_label': 'Launch Crew',
  'title': 'Stripe 키 저장 요청',
  'summary': 'Stripe live key를 볼트에 저장해 주세요.',
  'status': status,
  'decision_note': status == 'pending' ? null : 'Approved',
  'decided_by': status == 'pending' ? null : 'me',
  'created_at': '2026-01-02T03:04:05Z',
  'decided_at': status == 'pending' ? null : '2026-01-02T04:04:05Z',
  'fields': <Map<String, dynamic>>[
    fieldOverride ??
        <String, dynamic>{
          'id': 'api_key',
          'label': 'Stripe 비밀 키',
          'type': 'secret',
          'required': true,
          'placeholder': 'sk_live_...',
          'vault_name': 'stripe_key',
          'vault_kind': 'api_key',
          'service_hint': 'Stripe',
        },
  ],
  'answers': answers,
  if (withLease)
    'vault_lease': <String, dynamic>{
      'entry_name': 'github_token',
      'bot_id': 'builder',
      'ttl_seconds': 300,
      'reason': 'Deploy hotfix',
    },
};

Map<String, dynamic> _entryJson({
  String id = '1',
  String name = 'stripe_key',
  String label = 'Stripe live key',
  String kind = 'api_key',
  String serviceHint = 'Stripe',
  String hint = 'sk_live_...',
  List<String> allowedBots = const <String>['hubbot'],
  bool allowProxy = true,
  bool allowLease = false,
  bool allowSubdomains = false,
  String injectHeader = 'Authorization',
  String injectPrefix = 'Bearer ',
  String username = '',
}) => <String, dynamic>{
  'id': id,
  'name': name,
  'label': label,
  'kind': kind,
  'service_hint': serviceHint,
  'hint': hint,
  'allowed_bots': allowedBots,
  'allow_proxy': allowProxy,
  'allow_lease': allowLease,
  'allow_subdomains': allowSubdomains,
  'inject_header': injectHeader,
  'inject_prefix': injectPrefix,
  'username': username,
  'key_version': 1,
  'created_at': '2026-01-02T03:04:05Z',
  'updated_at': '2026-01-02T03:04:05Z',
  'created_by': 'human',
  'source_approval_id': null,
};

Future<HubController> _demoController({
  bool korean = true,
  DemoHubApiClient? demo,
}) async {
  SharedPreferences.setMockInitialValues({});
  final client =
      demo ?? DemoHubApiClient(korean: korean, replyDelay: Duration.zero);
  final controller = HubController(
    enableNotifications: false,
    defaultLanguage: korean ? AppLanguage.ko : AppLanguage.en,
    clientFactory: (_) => client,
  );
  addTearDown(controller.dispose);
  await controller.init();
  await controller.enterDemoMode();
  return controller;
}

Future<void> _pumpVaultSheet(
  WidgetTester tester,
  HubController controller, {
  required ThemeMode mode,
}) async {
  await tester.pumpWidget(
    MaterialApp(
      theme: buildLightTheme(),
      darkTheme: buildDarkTheme(),
      themeMode: mode,
      home: MediaQuery(
        data: const MediaQueryData(
          size: Size(360, 640),
          textScaler: TextScaler.linear(1.3),
        ),
        child: Scaffold(body: SecretVaultSheet(controller: controller)),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

void _setViewport360(WidgetTester tester) {
  tester.view.physicalSize = const Size(360, 640);
  tester.view.devicePixelRatio = 1.0;
  addTearDown(() {
    tester.view.resetPhysicalSize();
    tester.view.resetDevicePixelRatio();
  });
}

class _OverflowCapture {
  final List<FlutterErrorDetails> errors = <FlutterErrorDetails>[];
  void Function(FlutterErrorDetails)? _old;

  void install() {
    _old = FlutterError.onError;
    FlutterError.onError = (details) {
      if (details.exceptionAsString().contains('overflowed')) {
        errors.add(details);
      }
      _old?.call(details);
    };
  }

  void restore() {
    FlutterError.onError = _old;
  }
}

class _UnconfiguredVaultDemoClient extends DemoHubApiClient {
  _UnconfiguredVaultDemoClient() : super(korean: true, replyDelay: Duration.zero);

  @override
  Future<VaultAdminKeyStatus?> fetchVaultAdminKeyStatus() async => null;

  @override
  Future<VaultStatus> fetchVaultStatus({String? vaultAdminToken}) async =>
      const VaultStatus(
        configured: false,
        adminKeyConfigured: false,
        masterKeyConfigured: false,
      );
}

class _ErroringUnlockDemoClient extends DemoHubApiClient {
  _ErroringUnlockDemoClient(this.statusCode)
    : super(korean: true, replyDelay: Duration.zero);

  final int statusCode;

  @override
  Future<VaultUnlockSession> unlockVault(String adminKey) async {
    throw HubApiException('forced unlock error', statusCode: statusCode);
  }
}

class _FormCall {
  _FormCall(
    this.decision, {
    this.answers,
    this.selectedOption,
    this.selectedOptions,
    this.otherText,
  });

  final String decision;
  final Map<String, dynamic>? answers;
  final String? selectedOption;
  final List<String>? selectedOptions;
  final String? otherText;
}

Future<List<_FormCall>> _pumpForm(
  WidgetTester tester,
  HumanApproval approval, {
  ApprovalFormDraft? draft,
  ThemeData? theme,
  AppStrings strings = const AppStrings.ko(),
  double textScale = 1.0,
  Size size = const Size(390, 844),
  Future<bool> Function()? onRequestVaultUnlock,
  void Function()? onDraftChanged,
}) async {
  final calls = <_FormCall>[];
  await tester.pumpWidget(
    MaterialApp(
      theme: theme ?? buildDarkTheme(),
      home: MediaQuery(
        data: MediaQueryData(
          size: size,
          textScaler: TextScaler.linear(textScale),
        ),
        child: Scaffold(
          body: SingleChildScrollView(
            padding: const EdgeInsets.all(10),
            child: ApprovalFormWidget(
              approval: approval,
              draft: draft ?? ApprovalFormDraft(),
              strings: strings,
              onDraftChanged: onDraftChanged,
              onRequestVaultUnlock: onRequestVaultUnlock,
              onDecide:
                  ({
                    required String decision,
                    String? note,
                    String? selectedOption,
                    List<String>? selectedOptions,
                    String? otherText,
                    Map<String, dynamic>? answers,
                  }) async {
                    calls.add(
                      _FormCall(
                        decision,
                        answers: answers,
                        selectedOption: selectedOption,
                        selectedOptions: selectedOptions,
                        otherText: otherText,
                      ),
                    );
                  },
              onRevise: () => calls.add(_FormCall('revised')),
            ),
          ),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
  return calls;
}

Future<void> _waitOutSnack(WidgetTester tester) async {
  await tester.pump(const Duration(seconds: 5));
  await tester.pumpAndSettle();
}

void main() {
  group('Vault model JSON parsing', () {
    test('VaultStatus parses snake_case, camelCase and inferred configured', () {
      final status = VaultStatus.fromJson({
        'configured': true,
        'admin_key_configured': true,
        'master_key_configured': true,
        'entry_count': 3,
        'bot_key_count': 2,
        'active_lease_count': 1,
      });
      expect(status.configured, isTrue);
      expect(status.adminKeyConfigured, isTrue);
      expect(status.masterKeyConfigured, isTrue);
      expect(status.entryCount, 3);
      expect(status.botKeyCount, 2);
      expect(status.activeLeaseCount, 1);

      final camel = VaultStatus.fromJson({
        'adminKeyConfigured': true,
        'masterKeyConfigured': true,
        'entryCount': 9,
        'botKeyCount': 4,
        'activeLeaseCount': 2,
      });
      expect(camel.configured, isTrue);
      expect(camel.entryCount, 9);
      expect(camel.botKeyCount, 4);
      expect(camel.activeLeaseCount, 2);

      final unconfigured = VaultStatus.fromJson({
        'admin_key_configured': false,
        'master_key_configured': false,
      });
      expect(unconfigured.configured, isFalse);
      expect(unconfigured.toJson()['entry_count'], 0);
    });

    test('VaultEntry parses masked metadata, ACL, proxy and lease flags', () {
      final entry = VaultEntry.fromJson({
        ..._entryJson(
          name: 'openai_key',
          label: 'OpenAI key',
          kind: 'api_key',
          serviceHint: 'OpenAI',
          hint: 'sk-...',
          allowedBots: const <String>['hubbot', 'builder'],
          allowProxy: true,
          allowLease: true,
        ),
        'created_at': '2026-01-01T00:00:00Z',
        'updated_at': '2026-01-02T00:00:00Z',
      });
      expect(entry.name, 'openai_key');
      expect(entry.label, 'OpenAI key');
      expect(entry.kind, 'api_key');
      expect(entry.serviceHint, 'OpenAI');
      expect(entry.hint, 'sk-...');
      expect(entry.id, '1');
      expect(entry.allowedBots, ['hubbot', 'builder']);
      expect(entry.allowProxy, isTrue);
      expect(entry.allowLease, isTrue);
      expect(entry.createdAt, '2026-01-01T00:00:00Z');
      expect(entry.updatedAt, '2026-01-02T00:00:00Z');
      final json = entry.toJson();
      expect(json['allow_proxy'], isTrue);
      expect(json['allow_lease'], isTrue);
      expect(json.containsKey('proxy'), isFalse);
      expect(json.containsKey('lease'), isFalse);

      final camel = VaultEntry.fromJson({
        'entryName': 'gh',
        'allowedBots': ['a'],
        'proxyEnabled': true,
        'leaseEnabled': true,
        'serviceHint': 'GitHub',
      });
      expect(camel.name, 'gh');
      expect(camel.allowedBots, ['a']);
      expect(camel.allowProxy, isTrue);
      expect(camel.allowLease, isTrue);
      expect(camel.serviceHint, 'GitHub');
    });

    test('ApprovalField secret parses vault_name, vault_kind and service_hint', () {
      final field = ApprovalField.fromJson({
        'id': 'api_key',
        'label': 'Stripe 비밀 키',
        'type': 'Secret',
        'required': true,
        'vault_name': 'stripe_key',
        'vault_kind': 'api_key',
        'service_hint': 'Stripe',
        'placeholder': 'sk_live_...',
      });
      expect(field.normalizedType, 'secret');
      expect(field.vaultName, 'stripe_key');
      expect(field.vaultKind, 'api_key');
      expect(field.serviceHint, 'Stripe');
      expect(field.required, isTrue);

      final json = field.toJson();
      expect(json['vault_name'], 'stripe_key');
      expect(json['vault_kind'], 'api_key');
      expect(json['service_hint'], 'Stripe');

      final camel = ApprovalField.fromJson({
        'id': 'token',
        'type': 'secret',
        'vaultName': 'gh_token',
        'vaultKind': 'token',
        'serviceHint': 'GitHub',
      });
      expect(camel.vaultName, 'gh_token');
      expect(camel.vaultKind, 'token');
      expect(camel.serviceHint, 'GitHub');

      final blank = ApprovalField.fromJson({
        'id': 'x',
        'type': 'secret',
        'vault_name': '   ',
      });
      expect(blank.vaultName, isNull);
      expect(blank.toJson().containsKey('vault_name'), isFalse);
    });

    test('VaultLeaseMeta parses and HumanApproval exposes vault gating getters', () {
      final meta = VaultLeaseMeta.fromJson({
        'entry_name': 'github_token',
        'bot_id': 'builder',
        'ttl_seconds': 300,
        'reason': 'Deploy hotfix',
      });
      expect(meta.entryName, 'github_token');
      expect(meta.botId, 'builder');
      expect(meta.ttlSeconds, 300);
      expect(meta.reason, 'Deploy hotfix');
      expect(VaultLeaseMeta.maybeFromJson(null), isNull);
      expect(VaultLeaseMeta.maybeFromJson('nope'), isNull);

      final approval = HumanApproval.fromJson({
        ..._secretApprovalJson(id: 77),
        'vault_lease': meta.toJson(),
        'vaultLease': meta.toJson(),
      });
      expect(approval.vaultLease, isNotNull);
      expect(approval.vaultLease!.entryName, 'github_token');
      expect(approval.hasSecretFields, isTrue);
      expect(approval.requiresVaultAdmin, isTrue);
      expect(approval.requiresInput, isTrue);
      expect(approval.toJson()['vault_lease'], isNotNull);
    });

    test('Secret and lease approvals require input so quick-approve skips them', () {
      final leaseOnly = HumanApproval.fromJson({
        'id': 78,
        'requester_id': 'builder',
        'title': 'Lease request',
        'status': 'pending',
        'vault_lease': {
          'entry_name': 'github_token',
          'bot_id': 'builder',
          'ttl_seconds': 300,
          'reason': 'Deploy',
        },
      });
      expect(leaseOnly.hasSecretFields, isFalse);
      expect(leaseOnly.requiresVaultAdmin, isTrue);
      expect(leaseOnly.requiresInput, isTrue);

      final plain = HumanApproval.fromJson({
        'id': 79,
        'requester_id': 'builder',
        'title': 'Plain field',
        'status': 'pending',
        'fields': [
          {'id': 'note', 'label': 'Note', 'type': 'text'},
        ],
      });
      expect(plain.hasSecretFields, isFalse);
      expect(plain.requiresVaultAdmin, isFalse);
      expect(plain.requiresInput, isTrue);

      final empty = HumanApproval.fromJson({
        'id': 80,
        'requester_id': 'builder',
        'title': 'Nothing',
        'status': 'pending',
      });
      expect(empty.requiresInput, isFalse);
      expect(empty.requiresVaultAdmin, isFalse);

      final inboxItem = CeoInboxDecideItem.fromJson({
        'key': 'decide:77',
        'id': 77,
        'title': 'Save secret',
        'requester_id': 'scout',
        'status': 'pending',
        'fields': [
          {
            'id': 'api_key',
            'type': 'secret',
            'vault_name': 'stripe_key',
            'service_hint': 'Stripe',
          },
        ],
        'vault_lease': {
          'entry_name': 'github_token',
          'bot_id': 'builder',
          'ttl_seconds': 300,
          'reason': 'Deploy',
        },
      });
      expect(inboxItem.requiresVaultAdmin, isTrue);
      expect(inboxItem.hasSecretFields, isTrue);
      expect(inboxItem.requiresInput, isTrue);
      final adapted = inboxItem.toHumanApproval();
      expect(adapted.vaultLease?.entryName, 'github_token');
      expect(adapted.requiresVaultAdmin, isTrue);
    });

    test('VaultBotKey, VaultLease and VaultAuditEntry parsing', () {
      final issued = VaultBotKey.fromJson({
        'id': 'bk_2',
        'bot_id': 'builder',
        'label': 'Deploy key',
        'created_at': '2026-01-02T03:04:05Z',
        'key': 'vbt_demo_000001_secret',
      });
      expect(issued.id, 'bk_2');
      expect(issued.botId, 'builder');
      expect(issued.label, 'Deploy key');
      expect(issued.rawKey, 'vbt_demo_000001_secret');
      expect(issued.isRevoked, isFalse);

      final listed = VaultBotKey.fromJson({
        'id': 'bk_2',
        'bot_id': 'builder',
        'label': 'Deploy key',
        'revoked_at': '2026-01-03T00:00:00Z',
      });
      expect(listed.rawKey, isNull);
      expect(listed.isRevoked, isTrue);

      final activeLease = VaultLease.fromJson({
        'id': 'lease_1',
        'entry_name': 'github_token',
        'bot_id': 'builder',
        'ttl_seconds': 300,
        'reason': 'Deploy',
        'status': 'active',
      });
      expect(activeLease.entryName, 'github_token');
      expect(activeLease.botId, 'builder');
      expect(activeLease.ttlSeconds, 300);
      expect(activeLease.isActive, isTrue);
      expect(activeLease.isRevoked, isFalse);

      final revoked = VaultLease.fromJson({
        'lease_id': 'lease_2',
        'entry': 'stripe_key',
        'botId': 'scout',
        'ttl': 60,
        'revoked_at': '2026-01-03T00:00:00Z',
      });
      expect(revoked.id, 'lease_2');
      expect(revoked.entryName, 'stripe_key');
      expect(revoked.status, 'revoked');
      expect(revoked.isRevoked, isTrue);
      expect(revoked.isActive, isFalse);

      final audit = VaultAuditEntry.fromJson({
        'id': 'audit_9',
        'action': 'lease_revoked',
        'entry_name': 'stripe_key',
        'bot_id': 'scout',
        'actor': 'admin',
        'detail': 'Revoked by admin',
        'created_at': '2026-01-02T03:04:05Z',
        'ok': true,
      });
      expect(audit.action, 'lease_revoked');
      expect(audit.entryName, 'stripe_key');
      expect(audit.botId, 'scout');
      expect(audit.actor, 'admin');
      expect(audit.detail, 'Revoked by admin');
      expect(audit.ok, isTrue);

      final failed = VaultAuditEntry.fromJson({
        'action': 'unlock_failed',
        'failed': true,
      });
      expect(failed.ok, isFalse);
    });
  });

  group('Vault API client wire format', () {
    test('decideApproval sends X-Vault-Admin-Token and secret_capable only when provided', () async {
      final requests = <http.Request>[];
      final mock = MockClient((req) async {
        requests.add(req);
        if (req.url.path == '/api/approvals/43/decide') {
          return _jsonResponse({
            'approval': _secretApprovalJson(
              id: 43,
              status: 'approved',
              answers: {
                'vault_ref': 'vault://stripe_key',
                'stored': true,
              },
            ),
          });
        }
        return _jsonResponse({});
      });
      final api = HubApiClient(
        baseUrl: 'https://hub.example.com',
        token: 'token',
        httpClient: mock,
      );

      final approved = await api.decideApproval(
        43,
        decision: 'approved',
        answers: {'api_key': 'sk-secret'},
        vaultAdminToken: '  vad_abc  ',
        secretCapable: true,
      );
      expect(approved.status, 'approved');
      expect(requests, hasLength(1));
      final first = requests.single;
      expect(first.method, 'POST');
      expect(first.url.path, '/api/approvals/43/decide');
      expect(_headerValue(first, 'X-Vault-Admin-Token'), 'vad_abc');
      final body = jsonDecode(first.body) as Map<String, dynamic>;
      expect(body['secret_capable'], isTrue);
      expect(body['answers'], {'api_key': 'sk-secret'});

      await api.decideApproval(
        43,
        decision: 'rejected',
        vaultAdminToken: '   ',
      );
      final second = requests[1];
      expect(_headerValue(second, 'X-Vault-Admin-Token'), isNull);
      final secondBody = jsonDecode(second.body) as Map<String, dynamic>;
      expect(secondBody.containsKey('secret_capable'), isFalse);
    });

    test('unlockVault and status parse responses', () async {
      final requests = <http.Request>[];
      final mock = MockClient((req) async {
        requests.add(req);
        if (req.url.path == '/api/vault/unlock') {
          return _jsonResponse({
            'admin_token': 'vad_issued',
            'expires_in': 600,
          });
        }
        if (req.url.path == '/api/vault/status') {
          return _jsonResponse({
            'status': {
              'configured': true,
              'admin_key_configured': true,
              'master_key_configured': true,
              'entry_count': 2,
              'bot_key_count': 1,
              'active_lease_count': 1,
            },
          });
        }
        return _jsonResponse({});
      });
      final api = HubApiClient(
        baseUrl: 'https://hub.example.com',
        token: 'token',
        httpClient: mock,
      );

      final status = await api.fetchVaultStatus();
      expect(status.configured, isTrue);
      expect(status.entryCount, 2);
      expect(status.botKeyCount, 1);
      expect(status.activeLeaseCount, 1);

      final session = await api.unlockVault('  admin-secret  ');
      expect(session.token, 'vad_issued');
      expect(session.expiresAt, isNotNull);
      expect(
        session.expiresAt!.isAfter(DateTime.now().toUtc()),
        isTrue,
      );
      final unlockReq = requests[1];
      expect(unlockReq.method, 'POST');
      expect(unlockReq.url.path, '/api/vault/unlock');
      expect(jsonDecode(unlockReq.body), {'admin_key': 'admin-secret'});
    });

    test('vault CRUD, bot key, lease and audit endpoints send X-Vault-Admin-Token', () async {
      final requests = <http.Request>[];
      final mock = MockClient((req) async {
        requests.add(req);
        final path = req.url.path;
        if (path == '/api/vault/entries' && req.method == 'GET') {
          return _jsonResponse({
            'entries': [_entryJson()],
          });
        }
        if (path == '/api/vault/entries' && req.method == 'POST') {
          return _jsonResponse({
            'ok': true,
            'entry': _entryJson(id: '9', name: 'new_key'),
          }, 201);
        }
        if (path == '/api/vault/entries/1' && req.method == 'PATCH') {
          return _jsonResponse({
            'ok': true,
            'entry': _entryJson(id: '1', name: 'stripe_key'),
          });
        }
        if (path == '/api/vault/entries/1' && req.method == 'DELETE') {
          return _jsonResponse({'ok': true});
        }
        if (path == '/api/vault/bot-keys' && req.method == 'GET') {
          return _jsonResponse({
            'bot_keys': [
              {
                'id': 'bk_1',
                'bot_id': 'hubbot',
                'label': 'HubBot demo key',
              },
            ],
          });
        }
        if (path == '/api/vault/bot-keys' && req.method == 'POST') {
          return _jsonResponse({
            'ok': true,
            'id': 7,
            'key': 'vbt_once_123',
            'bot_id': 'builder',
            'label': 'Deploy',
            'key_prefix': 'vbt_once_123',
            'created_at': '2026-01-02T03:04:05Z',
            'revoked_at': null,
          }, 201);
        }
        if (path == '/api/vault/bot-keys/7' && req.method == 'DELETE') {
          return _jsonResponse({'ok': true});
        }
        if (path == '/api/vault/leases' && req.method == 'GET') {
          return _jsonResponse({
            'leases': [
              {
                'id': 1,
                'entry_name': 'github_token',
                'bot_id': 'builder',
                'ttl_seconds': 300,
                'reason': 'Deploy',
                'status': 'active',
              },
            ],
          });
        }
        if (path == '/api/vault/leases/1/revoke' && req.method == 'POST') {
          return _jsonResponse({'ok': true});
        }
        if (path == '/api/vault/audit') {
          return _jsonResponse({
            'audit': [
              {
                'id': 'audit_1',
                'action': 'entry_created',
                'entry_name': 'stripe_key',
              },
            ],
          });
        }
        return _jsonResponse({});
      });
      final api = HubApiClient(
        baseUrl: 'https://hub.example.com',
        token: 'token',
        httpClient: mock,
      );
      const token = 'vad_token';

      final entries = await api.fetchVaultEntries(vaultAdminToken: token);
      expect(entries.single.name, 'stripe_key');
      expect(entries.single.allowProxy, isTrue);

      final created = await api.createVaultEntry(
        name: 'new_key',
        value: 'sk-new',
        label: 'New key',
        kind: 'api_key',
        serviceHint: 'Stripe',
        allowSubdomains: true,
        injectHeader: 'X-Api-Key',
        injectPrefix: '',
        username: 'svc-user',
        allowedBots: const ['hubbot'],
        allowProxy: true,
        allowLease: true,
        vaultAdminToken: token,
      );
      expect(created.name, 'new_key');
      final createReq = requests.last;
      expect(createReq.method, 'POST');
      expect(createReq.url.path, '/api/vault/entries');
      final createBody = jsonDecode(
        createReq.body,
      ) as Map<String, dynamic>;
      expect(createBody['name'], 'new_key');
      expect(createBody['value'], 'sk-new');
      expect(createBody['label'], 'New key');
      expect(createBody['kind'], 'api_key');
      expect(createBody['service_hint'], 'Stripe');
      expect(createBody['allow_subdomains'], isTrue);
      expect(createBody['inject_header'], 'X-Api-Key');
      expect(createBody['username'], 'svc-user');
      expect(createBody['allowed_bots'], ['hubbot']);
      expect(createBody['allow_proxy'], isTrue);
      expect(createBody['allow_lease'], isTrue);
      expect(createBody.containsKey('proxy'), isFalse);
      expect(createBody.containsKey('lease'), isFalse);
      expect(createBody.containsKey('hint'), isFalse);

      final updated = await api.updateVaultEntry(
        '1',
        value: 'sk-rotated',
        label: 'Stripe rotated',
        allowedBots: const ['builder'],
        allowProxy: false,
        allowLease: true,
        vaultAdminToken: token,
      );
      expect(updated.name, 'stripe_key');
      final updateReq = requests.last;
      expect(updateReq.method, 'PATCH');
      expect(updateReq.url.path, '/api/vault/entries/1');
      final updateBody = jsonDecode(updateReq.body) as Map<String, dynamic>;
      expect(updateBody['value'], 'sk-rotated');
      expect(updateBody['allowed_bots'], ['builder']);
      expect(updateBody['allow_proxy'], false);
      expect(updateBody['allow_lease'], true);
      expect(updateBody.containsKey('proxy'), isFalse);
      expect(updateBody.containsKey('lease'), isFalse);
      expect(updateBody.containsKey('name'), isFalse);

      await api.deleteVaultEntry('1', vaultAdminToken: token);
      expect(requests.last.method, 'DELETE');
      expect(requests.last.url.path, '/api/vault/entries/1');

      final botKeys = await api.fetchVaultBotKeys(vaultAdminToken: token);
      expect(botKeys.single.id, 'bk_1');
      expect(botKeys.single.rawKey, isNull);

      final issued = await api.createVaultBotKey(
        label: 'Deploy',
        botId: 'builder',
        vaultAdminToken: token,
      );
      expect(issued.id, '7');
      expect(issued.rawKey, 'vbt_once_123');
      final botKeyBody = jsonDecode(
        requests.last.body,
      ) as Map<String, dynamic>;
      expect(botKeyBody['label'], 'Deploy');
      expect(botKeyBody['bot_id'], 'builder');

      await api.revokeVaultBotKey('7', vaultAdminToken: token);
      expect(requests.last.method, 'DELETE');
      expect(requests.last.url.path, '/api/vault/bot-keys/7');
      expect(requests.last.body, isEmpty);

      final leases = await api.fetchVaultLeases(vaultAdminToken: token);
      expect(leases.single.id, '1');
      expect(leases.single.isActive, isTrue);

      await api.revokeVaultLease('1', vaultAdminToken: token);
      expect(requests.last.method, 'POST');
      expect(
        requests.last.url.path,
        '/api/vault/leases/1/revoke',
      );

      final audit = await api.fetchVaultAudit(
        limit: 50,
        vaultAdminToken: token,
      );
      expect(audit.single.action, 'entry_created');
      expect(requests.last.url.queryParameters['limit'], '50');

      for (final req in requests) {
        if (req.url.path == '/api/vault/entries' &&
            req.method == 'GET' ||
            req.url.path.startsWith('/api/vault/entries') ||
            req.url.path.startsWith('/api/vault/bot-keys') ||
            req.url.path.startsWith('/api/vault/leases') ||
            req.url.path == '/api/vault/audit') {
          expect(
            _headerValue(req, 'X-Vault-Admin-Token'),
            token,
            reason: 'missing vault token on ${req.method} ${req.url.path}',
          );
        }
      }
    });
  });

  group('DemoHubApiClient vault lifecycle', () {
    test('locked calls 403, unlock + entry CRUD + bot key once + lease revoke + audit', () async {
      final demo = DemoHubApiClient(korean: true, replyDelay: Duration.zero);
      // Real #369 contract: /api/vault/status requires X-Vault-Admin-Token.
      await expectLater(
        demo.fetchVaultStatus(),
        throwsA(
          predicate(
            (e) =>
                e is HubApiException &&
                e.statusCode == 403 &&
                e.errorCode == 'vault_human_auth_required',
          ),
        ),
      );

      await expectLater(
        demo.fetchVaultEntries(),
        throwsA(
          predicate(
            (e) => e is HubApiException && e.statusCode == 403,
          ),
        ),
      );
      await expectLater(
        demo.unlockVault('abc'),
        throwsA(
          predicate(
            (e) => e is HubApiException && e.statusCode == 403,
          ),
        ),
      );

      final session = await demo.unlockVault('demo-admin-key');
      expect(session.token, isNotEmpty);
      final token = session.token;

      final status = await demo.fetchVaultStatus(vaultAdminToken: token);
      expect(status.configured, isTrue);
      expect(status.unlocked, isTrue);
      expect(status.adminKeyConfigured, isTrue);
      expect(status.masterKeyConfigured, isTrue);
      expect(status.entryCount, 2);

      final entries = await demo.fetchVaultEntries(vaultAdminToken: token);
      expect(entries.map((e) => e.name), containsAll(['stripe_key', 'github_token']));
      expect(entries.every((e) => e.hint.isNotEmpty), isTrue);

      final created = await demo.createVaultEntry(
        name: 'openai_key',
        value: 'sk-openai-test',
        label: 'OpenAI key',
        kind: 'api_key',
        serviceHint: 'OpenAI',
        allowedBots: const ['hubbot', 'builder'],
        allowProxy: true,
        allowLease: true,
        vaultAdminToken: token,
      );
      expect(created.name, 'openai_key');
      expect(created.label, 'OpenAI key');
      expect(created.id, isNotEmpty);
      expect(created.allowedBots, ['hubbot', 'builder']);
      expect(created.allowProxy, isTrue);
      expect(created.allowLease, isTrue);

      await expectLater(
        demo.createVaultEntry(
          name: 'openai_key',
          value: 'dup',
          vaultAdminToken: token,
        ),
        throwsA(
          predicate(
            (e) => e is HubApiException && e.statusCode == 409,
          ),
        ),
      );

      final updated = await demo.updateVaultEntry(
        created.id,
        value: 'sk-openai-rotated',
        label: 'OpenAI rotated',
        allowedBots: const ['builder'],
        allowProxy: false,
        allowLease: false,
        vaultAdminToken: token,
      );
      expect(updated.label, 'OpenAI rotated');
      expect(updated.allowedBots, ['builder']);
      expect(updated.allowProxy, isFalse);
      expect(updated.allowLease, isFalse);

      final issued = await demo.createVaultBotKey(
        label: 'Deploy key',
        botId: 'builder',
        vaultAdminToken: token,
      );
      expect(issued.id, 'bk_2');
      expect(issued.rawKey, startsWith('vbt_'));
      final botKeys = await demo.fetchVaultBotKeys(vaultAdminToken: token);
      expect(botKeys.where((k) => k.id == issued.id), hasLength(1));
      expect(botKeys.every((k) => k.rawKey == null), isTrue);
      expect(botKeys.singleWhere((k) => k.id == 'bk_2').isRevoked, isFalse);

      await demo.revokeVaultBotKey(issued.id, vaultAdminToken: token);
      final revokedKeys = await demo.fetchVaultBotKeys(vaultAdminToken: token);
      expect(
        revokedKeys.singleWhere((k) => k.id == issued.id).isRevoked,
        isTrue,
      );

      await demo.revokeVaultLease('lease_1', vaultAdminToken: token);
      final leases = await demo.fetchVaultLeases(vaultAdminToken: token);
      expect(leases.singleWhere((l) => l.id == 'lease_1').isRevoked, isTrue);
      expect(leases.singleWhere((l) => l.id == 'lease_2').isRevoked, isTrue);

      final audit = await demo.fetchVaultAudit(
        limit: 100,
        vaultAdminToken: token,
      );
      expect(
        audit.map((e) => e.action),
        containsAll([
          'entry_created',
          'entry_rotated',
          'bot_key_created',
          'bot_key_revoked',
          'lease_revoked',
        ]),
      );

      await demo.deleteVaultEntry(created.id, vaultAdminToken: token);
      final afterDelete = await demo.fetchVaultEntries(vaultAdminToken: token);
      expect(afterDelete.any((e) => e.name == 'openai_key'), isFalse);
    });
  });

  group('HubController in-memory vault session', () {
    Future<(HubController, List<http.Request>)> connectedController() async {
      SharedPreferences.setMockInitialValues({});
      final requests = <http.Request>[];
      final mock = MockClient((req) async {
        requests.add(req);
        final path = req.url.path;
        if (path.endsWith('/api/vault/unlock')) {
          return _jsonResponse({
            'admin_token': 'vad_controller_token',
            'expires_in': 600,
          });
        }
        if (path.endsWith('/api/snapshot')) {
          return _jsonResponse({
            'peers': [
              {'id': 'me', 'alias': 'CEO', 'role': 'human', 'status': 'online'},
            ],
            'rooms': <Map<String, dynamic>>[],
            'recent_messages': <Map<String, dynamic>>[],
            'tasks': <Map<String, dynamic>>[],
            'task_counts': <String, int>{},
            'approvals': <Map<String, dynamic>>[],
            'pending_approvals_count': 0,
          });
        }
        if (path.endsWith('/api/inbox')) {
          return _jsonResponse({
            'ok': true,
            'generated_at': '2026-01-02T03:04:05Z',
            'counts': {
              'decide': 0,
              'unblock': 0,
              'respond': 0,
              'activity': 0,
              'total_action': 0,
            },
            'decide': <Map<String, dynamic>>[],
            'unblock': <Map<String, dynamic>>[],
            'respond': <Map<String, dynamic>>[],
            'activity': <Map<String, dynamic>>[],
          });
        }
        final decideMatch = RegExp(
          r'/api/approvals/(\d+)/decide$',
        ).firstMatch(path);
        if (req.method == 'POST' && decideMatch != null) {
          final id = int.parse(decideMatch.group(1)!);
          final decision =
              (jsonDecode(req.body) as Map<String, dynamic>)['decision']
                  ?.toString() ??
              'approved';
          return _jsonResponse({
            'approval': _secretApprovalJson(
              id: id,
              status: decision,
              answers: decision == 'approved'
                  ? {
                      'vault_ref': 'vault://stripe_key',
                      'stored': true,
                    }
                  : null,
            ),
          });
        }
        return _jsonResponse({});
      });
      final controller = HubController(
        enableNotifications: false,
        defaultLanguage: AppLanguage.ko,
        clientFactory: (profile) => HubApiClient(
          baseUrl: profile.url,
          token: profile.token,
          httpClient: mock,
        ),
      );
      addTearDown(controller.dispose);
      await controller.init();
      await controller.addAndActivateHub(
        url: 'https://hub.example.test',
        token: 'tok',
        name: 'Vault Hub',
      );
      return (controller, requests);
    }

    test('token stays in memory only, lock clears it, and no vault key reaches SharedPreferences', () async {
      final (controller, requests) = await connectedController();
      expect(controller.isVaultUnlocked, isFalse);
      expect(controller.vaultAdminToken, isNull);
      await expectLater(
        controller.fetchVaultEntries(),
        throwsA(
          predicate(
            (e) => e is HubApiException && e.statusCode == 403,
          ),
        ),
      );

      await controller.unlockVault('  super-secret-admin-key  ');
      expect(controller.isVaultUnlocked, isTrue);
      expect(controller.vaultAdminToken, 'vad_controller_token');
      expect(controller.vaultAdminExpiresAt, isNotNull);
      final unlockReq = requests.singleWhere(
        (r) => r.url.path == '/api/vault/unlock',
      );
      expect(jsonDecode(unlockReq.body), {'admin_key': 'super-secret-admin-key'});

      final prefs = await SharedPreferences.getInstance();
      final dumped = prefs
          .getKeys()
          .map((key) => '$key=${prefs.get(key)}')
          .join('\n');
      expect(dumped, isNot(contains('vad_controller_token')));
      expect(dumped, isNot(contains('super-secret-admin-key')));
      expect(
        prefs.getKeys().any((key) => key.toLowerCase().contains('vault')),
        isFalse,
      );

      controller.lockVault();
      expect(controller.isVaultUnlocked, isFalse);
      expect(controller.vaultAdminToken, isNull);
      await expectLater(
        controller.fetchVaultEntries(),
        throwsA(
          predicate(
            (e) => e is HubApiException && e.statusCode == 403,
          ),
        ),
      );
    });

    test('decideApproval forwards vault token and secretCapable', () async {
      final (controller, requests) = await connectedController();
      await controller.unlockVault('super-secret-admin-key');

      final approved = await controller.decideApproval(
        88,
        decision: 'approved',
        answers: {'api_key': 'sk-secret-value'},
        secretCapable: true,
      );
      expect(approved.status, 'approved');
      final decideReq = requests.lastWhere(
        (r) => r.url.path == '/api/approvals/88/decide',
      );
      expect(_headerValue(decideReq, 'X-Vault-Admin-Token'), 'vad_controller_token');
      final body = jsonDecode(decideReq.body) as Map<String, dynamic>;
      expect(body['secret_capable'], isTrue);
      expect(body['answers'], {'api_key': 'sk-secret-value'});

      controller.lockVault();
      await controller.decideApproval(
        89,
        decision: 'approved',
        answers: {
          'vault_ref': 'vault://stripe_key',
          'stored': true,
        },
        vaultAdminToken: 'vad_explicit_override',
        secretCapable: true,
      );
      final overrideReq = requests.lastWhere(
        (r) => r.url.path == '/api/approvals/89/decide',
      );
      expect(
        _headerValue(overrideReq, 'X-Vault-Admin-Token'),
        'vad_explicit_override',
      );
      // An explicit token does not silently unlock the in-memory session.
      expect(controller.isVaultUnlocked, isFalse);

      final rejected = await controller.decideApproval(
        90,
        decision: 'rejected',
        vaultAdminToken: 'vad_explicit_override',
      );
      expect(rejected.status, 'rejected');
      final rejectReq = requests.lastWhere(
        (r) => r.url.path == '/api/approvals/90/decide',
      );
      expect(
        _headerValue(rejectReq, 'X-Vault-Admin-Token'),
        'vad_explicit_override',
      );
    });
  });

  group('ApprovalFormWidget type:"secret"', () {
    testWidgets('renders masked input, target badge, eye/PEM toggles and never writes draft', (tester) async {
      final controller = await _demoController();
      const approvalId = 9101;
      final approval = HumanApproval.fromJson(_secretApprovalJson(id: approvalId));
      final draft = controller.draftForApproval(approvalId);
      final calls = await _pumpForm(
        tester,
        approval,
        draft: draft,
        onDraftChanged: () =>
            controller.updateApprovalDraft(approvalId, (_) {}),
        onRequestVaultUnlock: () async => true,
      );

      expect(find.text('보관 대상 · vault://stripe_key'), findsOneWidget);
      expect(find.text('Stripe'), findsOneWidget);
      expect(find.text('api_key'), findsOneWidget);
      expect(find.text('Stripe 비밀 키'), findsOneWidget);

      final inputFinder = find.byKey(
        const ValueKey('approval-form-9101-field-api_key-input'),
      );
      expect(inputFinder, findsOneWidget);
      TextField field() => tester.widget<TextField>(inputFinder);
      expect(field().obscureText, isTrue);
      expect(field().minLines, 1);
      expect(field().maxLines, 1);

      // Eye toggle reveals without changing the draft.
      await tester.tap(
        find.byKey(const ValueKey('approval-form-9101-field-api_key-eye')),
      );
      await tester.pump();
      expect(field().obscureText, isFalse);
      await tester.tap(
        find.byKey(const ValueKey('approval-form-9101-field-api_key-eye')),
      );
      await tester.pump();
      expect(field().obscureText, isTrue);

      // PEM toggle switches to a multi-line obscured editor.
      await tester.tap(
        find.byKey(
          const ValueKey('approval-form-9101-field-api_key-pem-toggle'),
        ),
      );
      await tester.pump();
      expect(field().minLines, greaterThanOrEqualTo(3));
      expect(field().maxLines, greaterThan(3));
      expect(field().obscureText, isFalse);

      const secretValue = 'sk_live_never_store_me';
      await tester.enterText(inputFinder, secretValue);
      await tester.pump();

      // Secret text lives only in the widget's transient controller.
      expect(field().controller?.text, secretValue);
      expect(draft.answers.containsKey('api_key'), isFalse);
      expect(
        draft.answers.values.any((v) => v.toString().contains(secretValue)),
        isFalse,
      );
      expect(
        controller.draftForApproval(approvalId).answers.isEmpty,
        isTrue,
      );
      expect(calls, isEmpty);
    });

    testWidgets('requires Vault unlock, submits secret, clears controller, and does not keep it in controller drafts', (tester) async {
      final controller = await _demoController();
      const approvalId = 9102;
      final approval = HumanApproval.fromJson(_secretApprovalJson(id: approvalId));
      final draft = controller.draftForApproval(approvalId);
      var unlockPrompts = 0;
      final calls = await _pumpForm(
        tester,
        approval,
        draft: draft,
        onDraftChanged: () =>
            controller.updateApprovalDraft(approvalId, (_) {}),
        onRequestVaultUnlock: () async {
          unlockPrompts++;
          return true;
        },
      );

      const inputFinderKey = ValueKey('approval-form-9102-field-api_key-input');
      const secretValue = 'sk_live_rotate_me';
      await tester.enterText(find.byKey(inputFinderKey), secretValue);
      await tester.pump();

      await tester.tap(
        find.byKey(const ValueKey('approval-form-9102-approve')),
      );
      await tester.pumpAndSettle();

      expect(unlockPrompts, 1);
      expect(calls, hasLength(1));
      expect(calls.single.decision, 'approved');
      expect(calls.single.answers, {'api_key': secretValue});

      // Transient controller is cleared immediately after submit.
      final input = tester.widget<TextField>(find.byKey(inputFinderKey));
      expect(input.controller?.text, isEmpty);

      // HubController's _approvalFormDrafts never received the secret.
      final controllerDraft = controller.draftForApproval(approvalId);
      expect(controllerDraft.answers.containsKey('api_key'), isFalse);
      expect(
        controllerDraft.answers.values.any(
          (v) => v.toString().contains(secretValue),
        ),
        isFalse,
      );
    });

    testWidgets('cancelled Vault unlock and missing required secret block submission', (tester) async {
      const approval = HumanApproval(
        id: 9103,
        requesterId: 'scout',
        title: 'Secret',
        fields: [
          ApprovalField(
            id: 'api_key',
            label: 'Stripe key',
            type: 'secret',
            required: true,
            vaultName: 'stripe_key',
            serviceHint: 'Stripe',
          ),
        ],
      );
      var unlockPrompts = 0;
      final calls = await _pumpForm(
        tester,
        approval,
        strings: const AppStrings.ko(),
        onRequestVaultUnlock: () async {
          unlockPrompts++;
          return false;
        },
      );

      // Empty required field fails validation before prompting unlock.
      await tester.tap(
        find.byKey(const ValueKey('approval-form-9103-approve')),
      );
      await tester.pumpAndSettle();
      expect(find.text('필수 항목입니다.'), findsOneWidget);
      expect(unlockPrompts, 0);
      expect(calls, isEmpty);

      await tester.enterText(
        find.byKey(const ValueKey('approval-form-9103-field-api_key-input')),
        'sk-cancelled-unlock',
      );
      await tester.tap(
        find.byKey(const ValueKey('approval-form-9103-approve')),
      );
      await tester.pumpAndSettle();
      expect(unlockPrompts, 1);
      expect(calls, isEmpty);
      // Secret remains in the transient field so the user can retry.
      final input = tester.widget<TextField>(
        find.byKey(const ValueKey('approval-form-9103-field-api_key-input')),
      );
      expect(input.controller?.text, 'sk-cancelled-unlock');
    });

    testWidgets('decided summary renders vault stored badge without raw map or hint', (tester) async {
      final approval = HumanApproval.fromJson(
        _secretApprovalJson(
          id: 9104,
          status: 'approved',
          answers: {
            'vault_ref': 'vault://stripe_key',
            'stored': true,
          },
        ),
      );
      final calls = await _pumpForm(tester, approval);
      expect(calls, isEmpty);
      expect(find.text('🔒 볼트 저장됨 (vault://stripe_key)'), findsOneWidget);
      expect(find.textContaining('vault_ref'), findsNothing);
      expect(find.textContaining('sk_live'), findsNothing);
      expect(find.textContaining('stored'), findsNothing);
      expect(
        find.byKey(const ValueKey('approval-form-9104-vault-stored')),
        findsOneWidget,
      );
    });

    testWidgets('decided nested secret answer collapses to vault reference', (tester) async {
      final approval = HumanApproval.fromJson({
        'id': 9105,
        'requester_id': 'scout',
        'title': 'Nested secret summary',
        'status': 'approved',
        'fields': [
          {
            'id': 'api_key',
            'label': 'Stripe key',
            'type': 'secret',
            'vault_name': 'stripe_key',
          },
        ],
        'answers': {
          'api_key': {
            'vault_ref': 'stripe_key',
            'stored': true,
          },
        },
      });
      await _pumpForm(tester, approval);
      expect(find.text('🔒 볼트 저장됨 (vault://stripe_key)'), findsOneWidget);
      expect(find.textContaining('stored'), findsNothing);
      expect(find.textContaining('vault_ref'), findsNothing);
    });
  });

  group('ApprovalFormWidget vault_lease', () {
    HumanApproval leaseApproval({int id = 9201}) => HumanApproval.fromJson({
      'id': id,
      'requester_id': 'builder',
      'title': 'Lease request',
      'status': 'pending',
      'vault_lease': {
        'entry_name': 'github_token',
        'bot_id': 'builder',
        'ttl_seconds': 300,
        'reason': 'Deploy hotfix',
      },
    });

    testWidgets('renders verified lease metadata plus unverified bot reason', (tester) async {
      final approval = HumanApproval.fromJson({
        'id': 9200,
        'requester_id': 'builder',
        'title': 'Lease request',
        'status': 'pending',
        'vault_lease': {
          'entry_name': 'github_token',
          'bot_id': 'builder',
          'ttl_seconds': 300,
          'reason': 'Deploy hotfix',
        },
      });
      expect(approval.hasSecretFields, isFalse);
      expect(approval.requiresVaultAdmin, isTrue);

      final calls = await _pumpForm(tester, approval);
      expect(calls, isEmpty);
      expect(find.text('🔐 볼트 1회성 임대 요청'), findsOneWidget);
      expect(find.text('vault://github_token'), findsOneWidget);
      expect(find.text('봇 builder'), findsOneWidget);
      expect(find.text('TTL 300초'), findsOneWidget);
      expect(
        find.text('봇 요청 사유 (미검증): Deploy hotfix'),
        findsOneWidget,
      );
      expect(find.textContaining('1회 평문'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('approval-form-9200-vault-lease-reason')),
        findsOneWidget,
      );
    });

    testWidgets('approval requires Vault unlock callback; cancellation blocks decision', (tester) async {
      final approval = leaseApproval(id: 9202);
      var unlockPrompts = 0;
      var allowUnlock = false;
      final calls = await _pumpForm(
        tester,
        approval,
        onRequestVaultUnlock: () async {
          unlockPrompts++;
          return allowUnlock;
        },
      );

      await tester.tap(
        find.byKey(const ValueKey('approval-form-9202-approve')),
      );
      await tester.pumpAndSettle();
      expect(unlockPrompts, 1);
      expect(calls, isEmpty);

      allowUnlock = true;
      await tester.tap(
        find.byKey(const ValueKey('approval-form-9202-approve')),
      );
      await tester.pumpAndSettle();
      expect(unlockPrompts, 2);
      expect(calls, hasLength(1));
      expect(calls.single.decision, 'approved');
    });

    testWidgets('reject and revise on a lease card require Vault unlock callback', (tester) async {
      final approval = leaseApproval(id: 9203);
      var unlockPrompts = 0;
      var allowUnlock = false;
      final calls = await _pumpForm(
        tester,
        approval,
        onRequestVaultUnlock: () async {
          unlockPrompts++;
          return allowUnlock;
        },
      );

      await tester.tap(
        find.byKey(const ValueKey('approval-form-9203-reject')),
      );
      await tester.pumpAndSettle();
      expect(unlockPrompts, 1);
      expect(calls, isEmpty);

      await tester.tap(
        find.byKey(const ValueKey('approval-form-9203-revise')),
      );
      await tester.pumpAndSettle();
      expect(unlockPrompts, 2);
      expect(calls, isEmpty);

      allowUnlock = true;
      await tester.tap(
        find.byKey(const ValueKey('approval-form-9203-reject')),
      );
      await tester.pumpAndSettle();
      expect(unlockPrompts, 3);
      expect(calls, hasLength(1));
      expect(calls.single.decision, 'rejected');

      await tester.tap(
        find.byKey(const ValueKey('approval-form-9203-revise')),
      );
      await tester.pumpAndSettle();
      expect(unlockPrompts, 4);
      expect(calls, hasLength(2));
      expect(calls.last.decision, 'revised');
    });
  });

  group('ApprovalFormWidget secret field reject', () {
    testWidgets('reject on a secret field card requires Vault unlock callback', (tester) async {
      final approval = HumanApproval.fromJson(_secretApprovalJson(id: 9102));
      var unlockPrompts = 0;
      var allowUnlock = false;
      final calls = await _pumpForm(
        tester,
        approval,
        onRequestVaultUnlock: () async {
          unlockPrompts++;
          return allowUnlock;
        },
      );

      await tester.tap(
        find.byKey(const ValueKey('approval-form-9102-reject')),
      );
      await tester.pumpAndSettle();
      expect(unlockPrompts, 1);
      expect(calls, isEmpty);

      allowUnlock = true;
      await tester.tap(
        find.byKey(const ValueKey('approval-form-9102-reject')),
      );
      await tester.pumpAndSettle();
      expect(unlockPrompts, 2);
      expect(calls, hasLength(1));
      expect(calls.single.decision, 'rejected');
    });
  });

  group('promptVaultAdminUnlock dialog', () {
    testWidgets('unlocks in memory and reuses existing token without dialog', (tester) async {
      final controller = await _demoController();
      String? result;
      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: Scaffold(
            body: Builder(
              builder: (context) => Center(
                child: ElevatedButton(
                  key: const ValueKey('open-unlock-dialog'),
                  onPressed: () async {
                    result = await promptVaultAdminUnlock(context, controller);
                  },
                  child: const Text('Unlock'),
                ),
              ),
            ),
          ),
        ),
      );

      await tester.tap(find.byKey(const ValueKey('open-unlock-dialog')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('vault-unlock-dialog')), findsOneWidget);

      await tester.enterText(
        find.byKey(const ValueKey('vault-unlock-key-input')),
        'demo-admin-key',
      );
      await tester.tap(find.byKey(const ValueKey('vault-unlock-submit-btn')));
      await tester.pumpAndSettle();

      expect(controller.isVaultUnlocked, isTrue);
      expect(result, isNotNull);
      expect(result, controller.vaultAdminToken);
      expect(find.byKey(const ValueKey('vault-unlock-dialog')), findsNothing);

      // Already unlocked -> no dialog and same token.
      result = null;
      await tester.tap(find.byKey(const ValueKey('open-unlock-dialog')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('vault-unlock-dialog')), findsNothing);
      expect(result, controller.vaultAdminToken);
    });

    testWidgets('shows inline error on 403 and keeps dialog open', (tester) async {
      final controller = await _demoController(
        demo: _ErroringUnlockDemoClient(403),
      );
      String? result;
      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: Scaffold(
            body: Builder(
              builder: (context) => Center(
                child: ElevatedButton(
                  key: const ValueKey('open-unlock-dialog'),
                  onPressed: () async {
                    result = await promptVaultAdminUnlock(context, controller);
                  },
                  child: const Text('Unlock'),
                ),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.byKey(const ValueKey('open-unlock-dialog')));
      await tester.pumpAndSettle();
      await tester.enterText(
        find.byKey(const ValueKey('vault-unlock-key-input')),
        'wrong-key',
      );
      await tester.tap(find.byKey(const ValueKey('vault-unlock-submit-btn')));
      await tester.pumpAndSettle();

      expect(find.byKey(const ValueKey('vault-unlock-error')), findsOneWidget);
      expect(find.textContaining('403'), findsOneWidget);
      expect(controller.isVaultUnlocked, isFalse);
      expect(result, isNull);
    });
  });

  group('SecretVaultSheet at 360x640 @ 1.3x', () {
    testWidgets('unconfigured state shows env guidance in light and dark with zero overflow', (tester) async {
      _setViewport360(tester);
      final overflow = _OverflowCapture()..install();
      addTearDown(overflow.restore);

      for (final mode in [ThemeMode.light, ThemeMode.dark]) {
        final controller = await _demoController(
          demo: _UnconfiguredVaultDemoClient(),
        );
        await _pumpVaultSheet(tester, controller, mode: mode);
        expect(
          find.byKey(const ValueKey('secret-vault-unconfigured')),
          findsOneWidget,
        );
        expect(find.text('CLAUDE_PEERS_VAULT_ADMIN_KEY'), findsOneWidget);
        expect(find.text('CLAUDE_PEERS_VAULT_MASTER_KEY'), findsOneWidget);
        expect(tester.takeException(), isNull);
        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pumpAndSettle();
      }
      expect(overflow.errors, isEmpty);
    });

    testWidgets('locked state shows inline 403 and 429 errors with zero overflow', (tester) async {
      _setViewport360(tester);
      final overflow = _OverflowCapture()..install();
      addTearDown(overflow.restore);

      for (final code in [403, 429]) {
        for (final mode in [ThemeMode.light, ThemeMode.dark]) {
          final controller = await _demoController(
            demo: _ErroringUnlockDemoClient(code),
          );
          await _pumpVaultSheet(tester, controller, mode: mode);
          expect(
            find.byKey(const ValueKey('secret-vault-locked')),
            findsOneWidget,
          );
          await tester.enterText(
            find.byKey(const ValueKey('secret-vault-admin-key-input')),
            'wrong-key-1234',
          );
          await tester.tap(
            find.byKey(const ValueKey('secret-vault-unlock-btn')),
          );
          await tester.pumpAndSettle();
          expect(
            find.byKey(const ValueKey('secret-vault-error')),
            findsOneWidget,
          );
          expect(find.textContaining('$code'), findsOneWidget);
          expect(controller.isVaultUnlocked, isFalse);
          expect(tester.takeException(), isNull);
          await tester.pumpWidget(const SizedBox.shrink());
          await tester.pumpAndSettle();
        }
      }
      expect(overflow.errors, isEmpty);
    });

    testWidgets('full CRUD, bot keys, leases, audit and lock flow in light and dark with zero overflow', (tester) async {
      _setViewport360(tester);
      final overflow = _OverflowCapture()..install();
      addTearDown(overflow.restore);

      final platformCalls = <MethodCall>[];
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
        platformCalls.add(call);
        return null;
      });
      addTearDown(
        () => messenger.setMockMethodCallHandler(SystemChannels.platform, null),
      );

      for (final mode in [ThemeMode.light, ThemeMode.dark]) {
        final controller = await _demoController();
        await _pumpVaultSheet(tester, controller, mode: mode);

        // Locked -> unlock via the sheet password field.
        expect(
          find.byKey(const ValueKey('secret-vault-locked')),
          findsOneWidget,
        );
        await tester.enterText(
          find.byKey(const ValueKey('secret-vault-admin-key-input')),
          'demo-admin-key',
        );
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-unlock-btn')),
        );
        await tester.pumpAndSettle();
        expect(controller.isVaultUnlocked, isTrue);
        expect(
          find.byKey(const ValueKey('secret-vault-tab-entries')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('secret-vault-tab-bot-keys')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('secret-vault-tab-leases')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('secret-vault-tab-audit')),
          findsOneWidget,
        );
        expect(find.text('비밀값'), findsWidgets);

        // Masked entry cards show metadata and badges.
        expect(
          find.byKey(const ValueKey('secret-vault-entry-stripe_key')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('secret-vault-entry-github_token')),
          findsOneWidget,
        );
        expect(find.text('Stripe live key'), findsOneWidget);
        expect(find.text('stripe_key'), findsOneWidget);
        expect(find.text('힌트: sk_live_...'), findsOneWidget);
        expect(find.text('허용 봇: hubbot'), findsOneWidget);
        expect(find.text('프록시'), findsOneWidget);
        expect(find.text('임대 가능'), findsOneWidget);

        // Add entry.
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-add-entry')),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('secret-vault-entry-dialog')),
          findsOneWidget,
        );
        await tester.enterText(
          find.byKey(const ValueKey('secret-vault-entry-name-input')),
          'openai_key',
        );
        await tester.enterText(
          find.byKey(const ValueKey('secret-vault-entry-value-input')),
          'sk-openai-test',
        );
        await tester.enterText(
          find.byKey(const ValueKey('secret-vault-entry-label-input')),
          'OpenAI key',
        );
        await tester.enterText(
          find.byKey(const ValueKey('secret-vault-entry-kind-input')),
          'api_key',
        );
        await tester.enterText(
          find.byKey(const ValueKey('secret-vault-entry-service-hint-input')),
          'OpenAI',
        );
        await tester.enterText(
          find.byKey(const ValueKey('secret-vault-entry-hint-input')),
          'sk-...',
        );
        await tester.enterText(
          find.byKey(const ValueKey('secret-vault-entry-allowed-bots-input')),
          'hubbot, builder',
        );
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-entry-proxy-switch')),
        );
        await tester.pump();
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-entry-save')),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('secret-vault-entry-dialog')),
          findsNothing,
        );
        await _waitOutSnack(tester);
        expect(
          find.byKey(const ValueKey('secret-vault-entry-openai_key')),
          findsOneWidget,
        );
        expect(find.text('OpenAI key'), findsOneWidget);
        expect(find.text('허용 봇: hubbot, builder'), findsOneWidget);
        // Secret value is never displayed in the list.
        expect(find.textContaining('sk-openai-test'), findsNothing);

        // Rotate entry.
        await tester.ensureVisible(
          find.byKey(const ValueKey('secret-vault-rotate-openai_key')),
        );
        await tester.pumpAndSettle();
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-rotate-openai_key')),
        );
        await tester.pumpAndSettle();
        await tester.enterText(
          find.byKey(const ValueKey('secret-vault-rotate-value-input')),
          'sk-openai-rotated',
        );
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-entry-save')),
        );
        await tester.pumpAndSettle();
        await _waitOutSnack(tester);
        expect(
          find.byKey(const ValueKey('secret-vault-entry-openai_key')),
          findsOneWidget,
        );
        expect(find.textContaining('sk-openai-rotated'), findsNothing);

        // Edit ACL.
        await tester.ensureVisible(
          find.byKey(const ValueKey('secret-vault-edit-openai_key')),
        );
        await tester.pumpAndSettle();
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-edit-openai_key')),
        );
        await tester.pumpAndSettle();
        await tester.enterText(
          find.byKey(const ValueKey('secret-vault-entry-allowed-bots-input')),
          'hubbot, newbot',
        );
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-entry-save')),
        );
        await tester.pumpAndSettle();
        await _waitOutSnack(tester);
        expect(find.text('허용 봇: hubbot, newbot'), findsOneWidget);

        // Delete entry.
        await tester.ensureVisible(
          find.byKey(const ValueKey('secret-vault-delete-openai_key')),
        );
        await tester.pumpAndSettle();
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-delete-openai_key')),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('secret-vault-delete-confirm')),
          findsOneWidget,
        );
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-delete-confirm')),
        );
        await tester.pumpAndSettle();
        await _waitOutSnack(tester);
        expect(
          find.byKey(const ValueKey('secret-vault-entry-openai_key')),
          findsNothing,
        );

        // Bot keys tab: issue shows raw vbt_ key once with copy; revoke works.
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-tab-bot-keys')),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('secret-vault-bot-key-bk_1')),
          findsOneWidget,
        );
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-add-bot-key')),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('secret-vault-bot-key-dialog')),
          findsOneWidget,
        );
        await tester.enterText(
          find.byKey(const ValueKey('secret-vault-bot-key-label-input')),
          'Deploy key',
        );
        await tester.enterText(
          find.byKey(const ValueKey('secret-vault-bot-key-bot-input')),
          'builder',
        );
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-bot-key-save')),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('secret-vault-raw-key-dialog')),
          findsOneWidget,
        );
        final rawKeyText = tester
            .widget<SelectableText>(
              find.byKey(const ValueKey('secret-vault-raw-key')),
            )
            .data!;
        expect(rawKeyText, startsWith('vbt_'));
        platformCalls.clear();
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-copy-raw-key')),
        );
        await tester.pumpAndSettle();
        expect(
          platformCalls.any(
            (call) =>
                call.method == 'Clipboard.setData' &&
                (call.arguments as Map?)?['text'] == rawKeyText,
          ),
          isTrue,
        );
        expect(find.text('복사됨'), findsOneWidget);
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-raw-key-close')),
        );
        await tester.pumpAndSettle();
        await _waitOutSnack(tester);
        expect(find.text(rawKeyText), findsNothing);
        expect(
          find.byKey(const ValueKey('secret-vault-bot-key-bk_2')),
          findsOneWidget,
        );
        expect(find.text('Deploy key'), findsOneWidget);
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-revoke-bot-key-bk_2')),
        );
        await tester.pumpAndSettle();
        await _waitOutSnack(tester);
        expect(
          find.byKey(const ValueKey('secret-vault-revoke-bot-key-bk_2')),
          findsNothing,
        );

        // Leases tab: active lease can be revoked 1-tap; past lease remains.
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-tab-leases')),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('secret-vault-lease-lease_1')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('secret-vault-lease-lease_2')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('secret-vault-revoke-lease-lease_1')),
          findsOneWidget,
        );
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-revoke-lease-lease_1')),
        );
        await tester.pumpAndSettle();
        await _waitOutSnack(tester);
        expect(
          find.byKey(const ValueKey('secret-vault-revoke-lease-lease_1')),
          findsNothing,
        );
        expect(
          find.byKey(const ValueKey('secret-vault-lease-lease_1')),
          findsOneWidget,
        );

        // Audit tab.
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-tab-audit')),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('secret-vault-audit-list')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('secret-vault-audit-0')),
          findsOneWidget,
        );
        expect(find.textContaining('lease_revoked'), findsWidgets);
        expect(find.byKey(const ValueKey('secret-vault-audit-1')), findsOneWidget);

        // Lock button returns to the locked state.
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-lock-btn')),
        );
        await tester.pumpAndSettle();
        expect(controller.isVaultUnlocked, isFalse);
        expect(
          find.byKey(const ValueKey('secret-vault-locked')),
          findsOneWidget,
        );
        expect(tester.takeException(), isNull);

        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pumpAndSettle();
      }
      expect(overflow.errors, isEmpty);
    });

    testWidgets('showSecretVaultSheet opens the modal sheet at 360x640 without overflow', (tester) async {
      _setViewport360(tester);
      final overflow = _OverflowCapture()..install();
      addTearDown(overflow.restore);

      final controller = await _demoController();
      await tester.pumpWidget(
        MaterialApp(
          theme: buildLightTheme(),
          home: MediaQuery(
            data: const MediaQueryData(
              size: Size(360, 640),
              textScaler: TextScaler.linear(1.3),
            ),
            child: Scaffold(
              body: Builder(
                builder: (context) => Center(
                  child: ElevatedButton(
                    key: const ValueKey('open-secret-vault-sheet'),
                    onPressed: () => showSecretVaultSheet(context, controller),
                    child: const Text('Open Vault'),
                  ),
                ),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.byKey(const ValueKey('open-secret-vault-sheet')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('secret-vault-sheet')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('secret-vault-locked')),
        findsOneWidget,
      );
      expect(tester.takeException(), isNull);
      expect(overflow.errors, isEmpty);
    });
  });

  group('Approval cards zero overflow at 360x640 @ 1.3x', () {
    testWidgets('secret field and vault lease cards render in light and dark without overflow', (tester) async {
      _setViewport360(tester);
      final overflow = _OverflowCapture()..install();
      addTearDown(overflow.restore);

      final secretApproval = HumanApproval.fromJson(
        _secretApprovalJson(id: 9301),
      );
      final leaseApproval = HumanApproval.fromJson({
        'id': 9302,
        'requester_id': 'builder',
        'title': 'Lease request with a very long Korean title string for wrapping',
        'summary':
            '이 요청은 360px 화면에서 1.3배 텍스트 스케일로도 줄바꿈되어야 하는 긴 설명을 포함합니다.',
        'status': 'pending',
        'vault_lease': {
          'entry_name': 'github_deploy_token_with_long_name',
          'bot_id': 'builder-with-a-long-id',
          'ttl_seconds': 300,
          'reason':
              'Deploy the hotfix to production after the long approval chain completes.',
        },
      });

      for (final mode in [ThemeMode.light, ThemeMode.dark]) {
        final theme = mode == ThemeMode.dark
            ? buildDarkTheme()
            : buildLightTheme();
        await _pumpForm(
          tester,
          secretApproval,
          theme: theme,
          textScale: 1.3,
          size: const Size(360, 640),
          onRequestVaultUnlock: () async => true,
        );
        expect(tester.takeException(), isNull);
        expect(find.text('보관 대상 · vault://stripe_key'), findsOneWidget);

        await _pumpForm(
          tester,
          leaseApproval,
          theme: theme,
          textScale: 1.3,
          size: const Size(360, 640),
          onRequestVaultUnlock: () async => true,
        );
        expect(tester.takeException(), isNull);
        expect(find.text('🔐 볼트 1회성 임대 요청'), findsOneWidget);
        expect(
          find.textContaining('봇 요청 사유 (미검증)'),
          findsOneWidget,
        );
      }
      expect(overflow.errors, isEmpty);
    });
  });

  group('Vault admin key setup & rotation', () {
    test('VaultAdminKeyStatus parses none/db/env and VaultUnlockSession redacts token', () {
      final none = VaultAdminKeyStatus.fromJson({
        'ok': true,
        'configured': false,
        'source': 'none',
        'min_length': 16,
        'max_length': 512,
        'can_setup': true,
        'can_change': false,
        'master_key_state': 'ready',
        'hub_token_ready': true,
      });
      expect(none.isNone, isTrue);
      expect(none.canSetup, isTrue);
      expect(none.canChange, isFalse);
      expect(none.minLength, 16);
      expect(none.maxLength, 512);
      expect(none.updatedAt, isNull);

      final env = VaultAdminKeyStatus.fromJson({
        'ok': true,
        'configured': true,
        'source': 'env',
        'can_setup': false,
        'can_change': false,
        'master_key_state': 'ready',
        'hub_token_ready': true,
        'reason': 'env_locked',
      });
      expect(env.isEnv, isTrue);
      expect(env.isEnvLocked, isTrue);
      expect(env.toJson()['reason'], 'env_locked');

      final db = VaultAdminKeyStatus.fromJson({
        'ok': true,
        'configured': true,
        'source': 'db',
        'can_setup': false,
        'can_change': true,
        'master_key_state': 'ready',
        'hub_token_ready': true,
        'updated_at': '2026-12-26T00:00:00Z',
      });
      expect(db.isDb, isTrue);
      expect(db.canChange, isTrue);
      expect(db.updatedAt, isNotNull);

      const session = VaultUnlockSession(token: 'vad_super_secret_token');
      expect(session.toString(), isNot(contains('vad_super_secret_token')));
    });

    test('HubApiClient handles admin-key status 404 fallback, setup, change and error codes', () async {
      final requests = <http.Request>[];
      var nextStatus = 200;
      Map<String, dynamic> nextBody = {};
      final mock = MockClient((req) async {
        requests.add(req);
        return _jsonResponse(nextBody, nextStatus);
      });
      final api = HubApiClient(
        baseUrl: 'https://hub.example.com',
        token: 'hub-token',
        httpClient: mock,
      );

      // Legacy 404 -> null fallback.
      nextStatus = 404;
      nextBody = {'error': 'not_found'};
      expect(await api.fetchVaultAdminKeyStatus(), isNull);
      expect(requests.last.method, 'GET');
      expect(requests.last.url.path, '/api/vault/admin-key/status');

      // Setup success (201).
      nextStatus = 201;
      nextBody = {
        'ok': true,
        'source': 'db',
        'token': 'vad_setup_tok',
        'expires_at': '2026-12-26T01:00:00Z',
      };
      final setupSession = await api.setupVaultAdminKey(
        newAdminKey: '  1234567890abcdef  ',
        confirmAdminKey: '  1234567890abcdef  ',
      );
      expect(setupSession.token, 'vad_setup_tok');
      expect(requests.last.method, 'POST');
      expect(requests.last.url.path, '/api/vault/admin-key/setup');
      expect(jsonDecode(requests.last.body), {
        'new_admin_key': '1234567890abcdef',
        'confirm_admin_key': '1234567890abcdef',
      });

      // Change success (200).
      nextStatus = 200;
      nextBody = {
        'ok': true,
        'source': 'db',
        'token': 'vad_rotated_tok',
        'expires_at': '2026-12-26T01:30:00Z',
      };
      final changeSession = await api.changeVaultAdminKey(
        currentAdminKey: '1234567890abcdef',
        newAdminKey: 'abcdef1234567890',
        confirmAdminKey: 'abcdef1234567890',
      );
      expect(changeSession.token, 'vad_rotated_tok');
      expect(requests.last.url.path, '/api/vault/admin-key/change');
      expect(jsonDecode(requests.last.body), {
        'current_admin_key': '1234567890abcdef',
        'new_admin_key': 'abcdef1234567890',
        'confirm_admin_key': 'abcdef1234567890',
      });

      // Error code propagation.
      nextStatus = 409;
      nextBody = {
        'error': 'vault_admin_key_env_locked',
        'message': 'Vault admin key is managed by environment variable',
      };
      await expectLater(
        api.setupVaultAdminKey(
          newAdminKey: '1234567890abcdef',
          confirmAdminKey: '1234567890abcdef',
        ),
        throwsA(
          predicate(
            (e) =>
                e is HubApiException &&
                e.statusCode == 409 &&
                e.errorCode == 'vault_admin_key_env_locked',
          ),
        ),
      );
    });

    test('DemoHubApiClient setup & change lifecycle enforces length, match and rotation', () async {
      final demo = _AdminKeyDemoClient(
        initialStatus: const VaultAdminKeyStatus(
          configured: false,
          source: 'none',
          canSetup: true,
          canChange: false,
          masterKeyState: 'ready',
          hubTokenReady: true,
        ),
      );
      await expectLater(
        demo.setupVaultAdminKey(newAdminKey: 'short', confirmAdminKey: 'short'),
        throwsA(
          predicate(
            (e) =>
                e is HubApiException && e.errorCode == 'admin_key_too_short',
          ),
        ),
      );
      await expectLater(
        demo.setupVaultAdminKey(
          newAdminKey: '1234567890abcdef',
          confirmAdminKey: 'different12345678',
        ),
        throwsA(
          predicate(
            (e) => e is HubApiException && e.errorCode == 'admin_key_mismatch',
          ),
        ),
      );
      final s1 = await demo.setupVaultAdminKey(
        newAdminKey: '1234567890abcdef',
        confirmAdminKey: '1234567890abcdef',
      );
      expect(s1.token, isNotEmpty);

      await expectLater(
        demo.changeVaultAdminKey(
          currentAdminKey: 'wrong-current-key',
          newAdminKey: 'rotated-key-123456',
          confirmAdminKey: 'rotated-key-123456',
        ),
        throwsA(
          predicate(
            (e) =>
                e is HubApiException &&
                e.statusCode == 403 &&
                e.errorCode == 'vault_human_auth_required',
          ),
        ),
      );
      await expectLater(
        demo.changeVaultAdminKey(
          currentAdminKey: '1234567890abcdef',
          newAdminKey: '1234567890abcdef',
          confirmAdminKey: '1234567890abcdef',
        ),
        throwsA(
          predicate(
            (e) => e is HubApiException && e.errorCode == 'same_as_current',
          ),
        ),
      );
      final s2 = await demo.changeVaultAdminKey(
        currentAdminKey: '1234567890abcdef',
        newAdminKey: 'rotated-key-123456',
        confirmAdminKey: 'rotated-key-123456',
      );
      expect(s2.token, isNotEmpty);
      expect(
        (await demo.unlockVault('rotated-key-123456')).token,
        isNotEmpty,
      );
    });

    testWidgets('promptVaultAdminUnlock inline setup when source is none (approval card flow)', (tester) async {
      final demo = _AdminKeyDemoClient(
        initialStatus: const VaultAdminKeyStatus(
          configured: false,
          source: 'none',
          canSetup: true,
          canChange: false,
          masterKeyState: 'ready',
          hubTokenReady: true,
        ),
      );
      final controller = await _demoController(demo: demo);
      String? result;
      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: Scaffold(
            body: Builder(
              builder: (context) => Center(
                child: ElevatedButton(
                  key: const ValueKey('open-unlock-setup'),
                  onPressed: () async {
                    result = await promptVaultAdminUnlock(context, controller);
                  },
                  child: const Text('Unlock'),
                ),
              ),
            ),
          ),
        ),
      );

      await tester.tap(find.byKey(const ValueKey('open-unlock-setup')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('vault-unlock-setup-new-input')),
        findsOneWidget,
      );
      await tester.enterText(
        find.byKey(const ValueKey('vault-unlock-setup-new-input')),
        'new-admin-key-1234',
      );
      await tester.enterText(
        find.byKey(const ValueKey('vault-unlock-setup-confirm-input')),
        'mismatch-admin-key',
      );
      await tester.tap(
        find.byKey(const ValueKey('vault-unlock-setup-submit-btn')),
      );
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('vault-unlock-admin-key-error')),
        findsOneWidget,
      );
      expect(controller.isVaultUnlocked, isFalse);

      await tester.enterText(
        find.byKey(const ValueKey('vault-unlock-setup-confirm-input')),
        'new-admin-key-1234',
      );
      await tester.tap(
        find.byKey(const ValueKey('vault-unlock-setup-submit-btn')),
      );
      await tester.pumpAndSettle();

      expect(controller.isVaultUnlocked, isTrue);
      expect(result, controller.vaultAdminToken);

      final prefs = await SharedPreferences.getInstance();
      for (final key in prefs.getKeys()) {
        final raw = prefs.get(key)?.toString() ?? '';
        expect(raw, isNot(contains('new-admin-key-1234')));
        expect(raw, isNot(contains(result!)));
      }
    });

    testWidgets('promptVaultAdminUnlock env_locked shows notice with no change button', (tester) async {
      final demo = _AdminKeyDemoClient(
        initialStatus: const VaultAdminKeyStatus(
          configured: true,
          source: 'env',
          canSetup: false,
          canChange: false,
          masterKeyState: 'ready',
          hubTokenReady: true,
          reason: 'env_locked',
        ),
      );
      final controller = await _demoController(demo: demo);
      await tester.pumpWidget(
        MaterialApp(
          theme: buildLightTheme(),
          home: Scaffold(
            body: Builder(
              builder: (context) => ElevatedButton(
                key: const ValueKey('open-unlock-env'),
                onPressed: () => promptVaultAdminUnlock(context, controller),
                child: const Text('Unlock'),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.byKey(const ValueKey('open-unlock-env')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('vault-admin-key-env-locked-notice')),
        findsOneWidget,
      );
      expect(find.textContaining('CLAUDE_PEERS_VAULT_ADMIN_KEY'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('vault-unlock-open-change-btn')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('vault-unlock-setup-submit-btn')),
        findsNothing,
      );
    });

    testWidgets('promptVaultAdminUnlock legacy 404 falls back to unlock-only UI', (tester) async {
      final demo = _AdminKeyDemoClient(initialStatus: null);
      final controller = await _demoController(demo: demo);
      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: Scaffold(
            body: Builder(
              builder: (context) => ElevatedButton(
                key: const ValueKey('open-unlock-legacy'),
                onPressed: () => promptVaultAdminUnlock(context, controller),
                child: const Text('Unlock'),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.byKey(const ValueKey('open-unlock-legacy')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('vault-unlock-key-input')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('vault-unlock-open-change-btn')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('vault-unlock-setup-new-input')),
        findsNothing,
      );
    });

    testWidgets('promptVaultAdminUnlock prerequisite-blocked none hides setup button', (tester) async {
      final demo = _AdminKeyDemoClient(
        initialStatus: const VaultAdminKeyStatus(
          configured: false,
          source: 'none',
          canSetup: false,
          canChange: false,
          masterKeyState: 'missing',
          hubTokenReady: true,
          reason: 'master_key_missing',
        ),
      );
      final controller = await _demoController(demo: demo);
      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: Scaffold(
            body: Builder(
              builder: (context) => ElevatedButton(
                key: const ValueKey('open-unlock-blocked'),
                onPressed: () => promptVaultAdminUnlock(context, controller),
                child: const Text('Unlock'),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.byKey(const ValueKey('open-unlock-blocked')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('vault-unlock-prerequisite-notice')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('vault-unlock-setup-submit-btn')),
        findsNothing,
      );
    });

    testWidgets('SecretVaultSheet setup, rotation and env_locked at 360x640 @ 1.3x with zero overflow', (tester) async {
      _setViewport360(tester);
      final overflow = _OverflowCapture()..install();
      addTearDown(overflow.restore);

      // 1) source=none setup flow -> unlocks immediately into entries tab.
      for (final mode in [ThemeMode.light, ThemeMode.dark]) {
        final setupDemo = _AdminKeyDemoClient(
          initialStatus: const VaultAdminKeyStatus(
            configured: false,
            source: 'none',
            canSetup: true,
            canChange: false,
            masterKeyState: 'ready',
            hubTokenReady: true,
          ),
        );
        final controller = await _demoController(demo: setupDemo);
        await _pumpVaultSheet(tester, controller, mode: mode);
        expect(
          find.byKey(const ValueKey('secret-vault-admin-key-setup')),
          findsOneWidget,
        );
        await tester.enterText(
          find.byKey(const ValueKey('secret-vault-setup-new-input')),
          'setup-admin-key-5678',
        );
        await tester.enterText(
          find.byKey(const ValueKey('secret-vault-setup-confirm-input')),
          'setup-admin-key-5678',
        );
        await tester.tap(
          find.byKey(const ValueKey('secret-vault-setup-submit-btn')),
        );
        await tester.pumpAndSettle();
        expect(controller.isVaultUnlocked, isTrue);
        expect(
          find.byKey(const ValueKey('secret-vault-entries-list')),
          findsOneWidget,
        );
        expect(tester.takeException(), isNull);
        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pumpAndSettle();
      }

      // 2) source=db change flow from locked screen.
      final dbDemo = _AdminKeyDemoClient(
        initialStatus: const VaultAdminKeyStatus(
          configured: true,
          source: 'db',
          canSetup: false,
          canChange: true,
          masterKeyState: 'ready',
          hubTokenReady: true,
        ),
      );
      final dbController = await _demoController(demo: dbDemo);
      await _pumpVaultSheet(tester, dbController, mode: ThemeMode.dark);
      await tester.tap(find.byKey(const ValueKey('secret-vault-open-change-btn')));
      await tester.pumpAndSettle();
      await tester.enterText(
        find.byKey(const ValueKey('secret-vault-change-current-input')),
        'initial-admin-key-123',
      );
      await tester.enterText(
        find.byKey(const ValueKey('secret-vault-change-new-input')),
        'rotated-admin-key-999',
      );
      await tester.enterText(
        find.byKey(const ValueKey('secret-vault-change-confirm-input')),
        'rotated-admin-key-999',
      );
      await tester.tap(
        find.byKey(const ValueKey('secret-vault-change-submit-btn')),
      );
      await tester.pumpAndSettle();
      expect(dbController.isVaultUnlocked, isTrue);
      expect(
        find.byKey(const ValueKey('secret-vault-entries-list')),
        findsOneWidget,
      );
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pumpAndSettle();

      // 3) source=env env_locked notice with no dead button.
      final envDemo = _AdminKeyDemoClient(
        initialStatus: const VaultAdminKeyStatus(
          configured: true,
          source: 'env',
          canSetup: false,
          canChange: false,
          masterKeyState: 'ready',
          hubTokenReady: true,
          reason: 'env_locked',
        ),
      );
      final envController = await _demoController(demo: envDemo);
      await _pumpVaultSheet(tester, envController, mode: ThemeMode.light);
      expect(
        find.byKey(const ValueKey('secret-vault-env-locked-notice')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('secret-vault-open-change-btn')),
        findsNothing,
      );
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pumpAndSettle();

      // 4) source=none with master_key_missing shows only CLAUDE_PEERS_VAULT_MASTER_KEY.
      final missingMasterDemo = _AdminKeyDemoClient(
        initialStatus: const VaultAdminKeyStatus(
          configured: false,
          source: 'none',
          canSetup: false,
          canChange: false,
          masterKeyState: 'missing',
          hubTokenReady: true,
          reason: 'master_key_missing',
        ),
      );
      final missingMasterController = await _demoController(
        demo: missingMasterDemo,
      );
      await _pumpVaultSheet(
        tester,
        missingMasterController,
        mode: ThemeMode.light,
      );
      expect(
        find.byKey(const ValueKey('secret-vault-unconfigured')),
        findsOneWidget,
      );
      expect(find.text('CLAUDE_PEERS_VAULT_MASTER_KEY'), findsOneWidget);
      expect(find.text('CLAUDE_PEERS_VAULT_ADMIN_KEY'), findsNothing);
      expect(tester.takeException(), isNull);
      expect(overflow.errors, isEmpty);
    });

    testWidgets('live #369 contract: env locked -> wrong key -> valid key -> list', (tester) async {
      _setViewport360(tester);
      final overflow = _OverflowCapture()..install();
      addTearDown(overflow.restore);

      final envDemo = _AdminKeyDemoClient(
        initialStatus: const VaultAdminKeyStatus(
          configured: true,
          source: 'env',
          canSetup: false,
          canChange: false,
          masterKeyState: 'ready',
          hubTokenReady: true,
          reason: 'env_locked',
        ),
        envKey: 'correct-env-key-1234',
        strictBrokerStatusAuth: true,
      );
      final controller = await _demoController(demo: envDemo);
      await _pumpVaultSheet(tester, controller, mode: ThemeMode.dark);

      // Must show unlock input directly without hitting tokenless /status 403 error screen.
      expect(find.byKey(const ValueKey('secret-vault-status-error')), findsNothing);
      expect(find.byKey(const ValueKey('secret-vault-locked')), findsOneWidget);
      expect(find.byKey(const ValueKey('secret-vault-env-locked-notice')), findsOneWidget);
      expect(envDemo.tokenlessStatusCalls, 0);

      // Wrong key keeps unlock input visible and shows wrong-key message.
      await tester.enterText(
        find.byKey(const ValueKey('secret-vault-admin-key-input')),
        'wrong-env-key-0000',
      );
      await tester.tap(find.byKey(const ValueKey('secret-vault-unlock-btn')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('secret-vault-locked')), findsOneWidget);
      expect(find.byKey(const ValueKey('secret-vault-error')), findsOneWidget);
      expect(find.textContaining('올바르지 않습니다'), findsOneWidget);

      // Valid key unlocks and displays entries list.
      await tester.enterText(
        find.byKey(const ValueKey('secret-vault-admin-key-input')),
        'correct-env-key-1234',
      );
      await tester.tap(find.byKey(const ValueKey('secret-vault-unlock-btn')));
      await tester.pumpAndSettle();
      expect(controller.isVaultUnlocked, isTrue);
      expect(find.byKey(const ValueKey('secret-vault-entries-list')), findsOneWidget);
      expect(tester.takeException(), isNull);
      expect(overflow.errors, isEmpty);
    });

    testWidgets('live #369 contract: none -> setup -> immediate list -> close & reopen shows locked DB input', (tester) async {
      _setViewport360(tester);
      final overflow = _OverflowCapture()..install();
      addTearDown(overflow.restore);

      final demo = _AdminKeyDemoClient(
        initialStatus: const VaultAdminKeyStatus(
          configured: false,
          source: 'none',
          canSetup: true,
          canChange: false,
          masterKeyState: 'ready',
          hubTokenReady: true,
        ),
        strictBrokerStatusAuth: true,
      );
      final controller = await _demoController(demo: demo);
      await _pumpVaultSheet(tester, controller, mode: ThemeMode.light);

      expect(find.byKey(const ValueKey('secret-vault-admin-key-setup')), findsOneWidget);
      await tester.enterText(
        find.byKey(const ValueKey('secret-vault-setup-new-input')),
        'setup-live-key-12345',
      );
      await tester.enterText(
        find.byKey(const ValueKey('secret-vault-setup-confirm-input')),
        'setup-live-key-12345',
      );
      await tester.tap(find.byKey(const ValueKey('secret-vault-setup-submit-btn')));
      await tester.pumpAndSettle();

      // Immediately shows unlocked entries list without hitting 403 error screen.
      expect(controller.isVaultUnlocked, isTrue);
      expect(find.byKey(const ValueKey('secret-vault-status-error')), findsNothing);
      expect(find.byKey(const ValueKey('secret-vault-entries-list')), findsOneWidget);

      // Simulate close + lock + reopen -> shows DB locked input (NOT error screen).
      controller.lockVault();
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pumpAndSettle();
      await _pumpVaultSheet(tester, controller, mode: ThemeMode.dark);
      expect(find.byKey(const ValueKey('secret-vault-status-error')), findsNothing);
      expect(find.byKey(const ValueKey('secret-vault-locked')), findsOneWidget);
      expect(find.byKey(const ValueKey('secret-vault-open-change-btn')), findsOneWidget);
      expect(tester.takeException(), isNull);
      expect(overflow.errors, isEmpty);
    });

    testWidgets('live #369 contract: db locked -> unlock without error screen', (tester) async {
      _setViewport360(tester);
      final overflow = _OverflowCapture()..install();
      addTearDown(overflow.restore);

      final dbDemo = _AdminKeyDemoClient(
        initialStatus: const VaultAdminKeyStatus(
          configured: true,
          source: 'db',
          canSetup: false,
          canChange: true,
          masterKeyState: 'ready',
          hubTokenReady: true,
        ),
        initialDbKey: 'db-secret-key-123456',
        strictBrokerStatusAuth: true,
      );
      final controller = await _demoController(demo: dbDemo);
      await _pumpVaultSheet(tester, controller, mode: ThemeMode.light);

      expect(find.byKey(const ValueKey('secret-vault-status-error')), findsNothing);
      expect(find.byKey(const ValueKey('secret-vault-locked')), findsOneWidget);
      expect(dbDemo.tokenlessStatusCalls, 0);

      await tester.enterText(
        find.byKey(const ValueKey('secret-vault-admin-key-input')),
        'db-secret-key-123456',
      );
      await tester.tap(find.byKey(const ValueKey('secret-vault-unlock-btn')));
      await tester.pumpAndSettle();
      expect(controller.isVaultUnlocked, isTrue);
      expect(find.byKey(const ValueKey('secret-vault-entries-list')), findsOneWidget);
      expect(tester.takeException(), isNull);
      expect(overflow.errors, isEmpty);
    });

    testWidgets('legacy 404 hub: 403 on /status shows unlock input, 503 shows unconfigured', (tester) async {
      _setViewport360(tester);
      final overflow = _OverflowCapture()..install();
      addTearDown(overflow.restore);

      // 404 admin-key/status + 403 on /status -> unlock input.
      final legacyLocked = _AdminKeyDemoClient(
        initialStatus: null,
        legacyStatusCode: 403,
        legacyStatusErrorCode: 'vault_human_auth_required',
        strictBrokerStatusAuth: true,
      );
      final lockedCtrl = await _demoController(demo: legacyLocked);
      await _pumpVaultSheet(tester, lockedCtrl, mode: ThemeMode.dark);
      expect(find.byKey(const ValueKey('secret-vault-status-error')), findsNothing);
      expect(find.byKey(const ValueKey('secret-vault-locked')), findsOneWidget);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pumpAndSettle();

      // 404 admin-key/status + 503 vault_unconfigured on /status -> unconfigured guidance.
      final legacyUnconf = _AdminKeyDemoClient(
        initialStatus: null,
        legacyStatusCode: 503,
        legacyStatusErrorCode: 'vault_unconfigured',
        strictBrokerStatusAuth: true,
      );
      final unconfCtrl = await _demoController(demo: legacyUnconf);
      await _pumpVaultSheet(tester, unconfCtrl, mode: ThemeMode.light);
      expect(find.byKey(const ValueKey('secret-vault-status-error')), findsNothing);
      expect(find.byKey(const ValueKey('secret-vault-unconfigured')), findsOneWidget);
      expect(tester.takeException(), isNull);
      expect(overflow.errors, isEmpty);
    });

    testWidgets('configured=false on env/db shows prerequisite reason, not unlock input', (tester) async {
      _setViewport360(tester);
      final overflow = _OverflowCapture()..install();
      addTearDown(overflow.restore);

      for (final source in ['env', 'db']) {
        final demo = _AdminKeyDemoClient(
          initialStatus: VaultAdminKeyStatus(
            configured: false,
            source: source,
            canSetup: false,
            canChange: false,
            masterKeyState: 'missing',
            hubTokenReady: true,
            reason: 'master_key_missing',
          ),
          strictBrokerStatusAuth: true,
        );
        final ctrl = await _demoController(demo: demo);
        await _pumpVaultSheet(tester, ctrl, mode: ThemeMode.light);
        expect(find.byKey(const ValueKey('secret-vault-locked')), findsNothing);
        expect(find.byKey(const ValueKey('secret-vault-status-error')), findsNothing);
        expect(find.byKey(const ValueKey('secret-vault-unconfigured')), findsOneWidget);
        expect(find.text('CLAUDE_PEERS_VAULT_MASTER_KEY'), findsOneWidget);
        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pumpAndSettle();
      }
      expect(overflow.errors, isEmpty);
    });

    testWidgets('expired token on list fetch locks vault with re-lock message (not wrong key)', (tester) async {
      _setViewport360(tester);
      final overflow = _OverflowCapture()..install();
      addTearDown(overflow.restore);

      final dbDemo = _AdminKeyDemoClient(
        initialStatus: const VaultAdminKeyStatus(
          configured: true,
          source: 'db',
          canSetup: false,
          canChange: true,
          masterKeyState: 'ready',
          hubTokenReady: true,
        ),
        initialDbKey: 'db-secret-key-123456',
        strictBrokerStatusAuth: true,
      );
      final ctrl = await _demoController(demo: dbDemo);
      await ctrl.unlockVault('db-secret-key-123456');
      expect(ctrl.isVaultUnlocked, isTrue);

      // Simulate hub restart / expired in-memory token before entries load.
      dbDemo.expireSessionOnNextFetch = true;
      await _pumpVaultSheet(tester, ctrl, mode: ThemeMode.dark);

      expect(ctrl.isVaultUnlocked, isFalse);
      expect(find.byKey(const ValueKey('secret-vault-locked')), findsOneWidget);
      expect(find.byKey(const ValueKey('secret-vault-error')), findsOneWidget);
      expect(find.textContaining('다시 잠겼습니다'), findsOneWidget);
      expect(find.textContaining('올바르지 않습니다'), findsNothing);
      expect(tester.takeException(), isNull);
      expect(overflow.errors, isEmpty);
    });

    testWidgets('approval card #53 secret flow: none -> setup -> submit secret', (tester) async {
      final demo = _AdminKeyDemoClient(
        initialStatus: const VaultAdminKeyStatus(
          configured: false,
          source: 'none',
          canSetup: true,
          canChange: false,
          masterKeyState: 'ready',
          hubTokenReady: true,
        ),
        strictBrokerStatusAuth: true,
      );
      final ctrl = await _demoController(demo: demo);
      final approval = HumanApproval.fromJson(_secretApprovalJson(id: 53));
      String? decided;

      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: Scaffold(
            body: Builder(
              builder: (context) => SingleChildScrollView(
                padding: const EdgeInsets.all(10),
                child: ApprovalFormWidget(
                  approval: approval,
                  draft: ApprovalFormDraft(),
                  strings: const AppStrings.ko(),
                  onRequestVaultUnlock: () async {
                    final tok = await promptVaultAdminUnlock(context, ctrl);
                    return tok != null && tok.isNotEmpty;
                  },
                  onDecide: ({
                    required String decision,
                    String? note,
                    Map<String, dynamic>? answers,
                    String? selectedOption,
                    List<String>? selectedOptions,
                    String? otherText,
                    bool secretCapable = false,
                  }) async {
                    decided = decision;
                  },
                ),
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      await tester.enterText(
        find.byKey(const ValueKey('approval-form-53-field-api_key-input')),
        'sk_live_test_53_value',
      );
      await tester.tap(find.byKey(const ValueKey('approval-form-53-approve')));
      await tester.pumpAndSettle();

      // Opens inline setup dialog for source=none.
      expect(find.byKey(const ValueKey('vault-unlock-setup-new-input')), findsOneWidget);
      await tester.enterText(
        find.byKey(const ValueKey('vault-unlock-setup-new-input')),
        'card53-admin-key-123',
      );
      await tester.enterText(
        find.byKey(const ValueKey('vault-unlock-setup-confirm-input')),
        'card53-admin-key-123',
      );
      await tester.tap(find.byKey(const ValueKey('vault-unlock-setup-submit-btn')));
      await tester.pumpAndSettle();

      expect(ctrl.isVaultUnlocked, isTrue);
      expect(decided, 'approved');
      expect(find.byKey(const ValueKey('vault-unlock-dialog')), findsNothing);
    });
  });
}

class _AdminKeyDemoClient extends DemoHubApiClient {
  _AdminKeyDemoClient({
    required VaultAdminKeyStatus? initialStatus,
    this.strictBrokerStatusAuth = false,
    String? initialDbKey,
    this.envKey,
    this.legacyStatusCode,
    this.legacyStatusErrorCode,
  }) : _status = initialStatus,
       _dbKey = initialDbKey,
       super(korean: true, replyDelay: Duration.zero);

  VaultAdminKeyStatus? _status;
  String? _dbKey;
  final String? envKey;
  final bool strictBrokerStatusAuth;
  final int? legacyStatusCode;
  final String? legacyStatusErrorCode;
  bool expireSessionOnNextFetch = false;
  int tokenlessStatusCalls = 0;

  @override
  Future<VaultAdminKeyStatus?> fetchVaultAdminKeyStatus() async => _status;

  @override
  Future<VaultStatus> fetchVaultStatus({String? vaultAdminToken}) async {
    if (strictBrokerStatusAuth) {
      if (_status == null && legacyStatusCode != null) {
        tokenlessStatusCalls++;
        throw HubApiException(
          'legacy status error',
          statusCode: legacyStatusCode,
          errorCode: legacyStatusErrorCode,
        );
      }
      if (_status != null && _status!.isNone) {
        throw HubApiException(
          'Vault admin key is missing or too short',
          statusCode: 503,
          errorCode: 'vault_unconfigured',
        );
      }
      if ((vaultAdminToken ?? '').trim().isEmpty) {
        tokenlessStatusCalls++;
        throw HubApiException(
          'Vault human admin authentication required',
          statusCode: 403,
          errorCode: 'vault_human_auth_required',
        );
      }
      return const VaultStatus(configured: true, unlocked: true);
    }
    final configured = _status == null ? true : _status!.configured;
    return VaultStatus(
      configured: configured,
      unlocked: (vaultAdminToken ?? '').trim().isNotEmpty,
      adminKeyConfigured: configured,
      masterKeyConfigured: true,
    );
  }

  @override
  Future<List<VaultEntry>> fetchVaultEntries({String? vaultAdminToken}) async {
    if (expireSessionOnNextFetch) {
      expireSessionOnNextFetch = false;
      throw HubApiException(
        'Vault human admin authentication required',
        statusCode: 403,
        errorCode: 'vault_human_auth_required',
      );
    }
    return super.fetchVaultEntries(vaultAdminToken: vaultAdminToken);
  }

  @override
  Future<VaultUnlockSession> setupVaultAdminKey({
    required String newAdminKey,
    String? confirmAdminKey,
  }) async {
    if (_status?.isEnv == true) {
      throw HubApiException(
        'env locked',
        statusCode: 409,
        errorCode: 'vault_admin_key_env_locked',
      );
    }
    if (newAdminKey.trim().length < 16) {
      throw HubApiException(
        'too short',
        statusCode: 400,
        errorCode: 'admin_key_too_short',
      );
    }
    if (confirmAdminKey != null && confirmAdminKey.trim() != newAdminKey.trim()) {
      throw HubApiException(
        'mismatch',
        statusCode: 400,
        errorCode: 'admin_key_mismatch',
      );
    }
    _dbKey = newAdminKey.trim();
    _status = const VaultAdminKeyStatus(
      configured: true,
      source: 'db',
      canSetup: false,
      canChange: true,
      masterKeyState: 'ready',
      hubTokenReady: true,
    );
    return super.unlockVault(_dbKey!);
  }

  @override
  Future<VaultUnlockSession> changeVaultAdminKey({
    required String currentAdminKey,
    required String newAdminKey,
    String? confirmAdminKey,
  }) async {
    if (_dbKey != null && currentAdminKey.trim() != _dbKey) {
      throw HubApiException(
        'invalid current',
        statusCode: 403,
        errorCode: 'vault_human_auth_required',
      );
    }
    if (newAdminKey.trim() == currentAdminKey.trim()) {
      throw HubApiException(
        'same as current',
        statusCode: 400,
        errorCode: 'same_as_current',
      );
    }
    _dbKey = newAdminKey.trim();
    return super.unlockVault(_dbKey!);
  }

  @override
  Future<VaultUnlockSession> unlockVault(String adminKey) async {
    final trimmed = adminKey.trim();
    if (_status?.isEnv == true && envKey != null && trimmed != envKey) {
      throw HubApiException(
        'Invalid admin_key',
        statusCode: 403,
        errorCode: 'vault_human_auth_required',
      );
    }
    if (_dbKey != null && trimmed != _dbKey) {
      throw HubApiException(
        'invalid key',
        statusCode: 403,
        errorCode: 'vault_human_auth_required',
      );
    }
    return super.unlockVault(adminKey);
  }
}
