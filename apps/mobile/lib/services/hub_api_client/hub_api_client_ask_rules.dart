part of '../hub_api_client.dart';

/// What HubBot no longer asks about (`/hubbot/rules`).
extension HubApiClientAskRules on HubApiClient {
  /// `null` for a hub without such rules.
  Future<List<HubBotAskRule>?> _fetchAskRules() async {
    try {
      final data = await _requestHubBot('GET', '/hubbot/rules');
      return HubBotAskRule.parseAll(data['rules']);
    } on HubApiException catch (e) {
      if (e.statusCode == 404 || e.statusCode == 405) return null;
      rethrow;
    }
  }

  Future<void> setHubBotAskRule(int id, {required bool enabled}) =>
      _requestHubBot('PATCH', '/hubbot/rules/$id', body: {'enabled': enabled});

  Future<void> deleteHubBotAskRule(int id) =>
      _requestHubBot('DELETE', '/hubbot/rules/$id');
}
