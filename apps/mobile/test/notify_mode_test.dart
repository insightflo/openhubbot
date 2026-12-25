import 'package:flutter_test/flutter_test.dart';
import 'package:peers_bridge_mobile/models/notify_mode.dart';

void main() {
  test('parseIncidentMarkerKindMobile mirrors broker strict parser', () {
    expect(parseIncidentMarkerKindMobile('[장애] API-Gateway\n세부'), 'open');
    expect(parseIncidentMarkerKindMobile('[장애해소] api-gateway'), 'resolve');
    expect(parseIncidentMarkerKindMobile('```\n[장애] db\n```'), isNull);
    expect(parseIncidentMarkerKindMobile('~~~\n[장애] db\n~~~'), isNull);
    expect(parseIncidentMarkerKindMobile('> [장애] db'), isNull);
    expect(parseIncidentMarkerKindMobile('`[장애] db`'), isNull);
    expect(parseIncidentMarkerKindMobile('참고: [장애] db'), isNull);
    expect(parseIncidentMarkerKindMobile('[장애] ---'), isNull);
    expect(normalizeIncidentTargetKeyMobile('[장애] x'), 'x');
    expect(normalizeIncidentTargetKeyMobile('[장애] [api]'), 'api');
  });

  test('canDispatchMobileAlert enforces 4-tier matrix', () {
    expect(canDispatchMobileAlert('off', kind: 'approval'), isFalse);
    expect(canDispatchMobileAlert('off', kind: 'incident_open'), isFalse);
    expect(canDispatchMobileAlert('decisions', kind: 'approval'), isTrue);
    expect(canDispatchMobileAlert('decisions', kind: 'daily_briefing'), isTrue);
    expect(canDispatchMobileAlert('decisions', kind: 'direct_reply', isDirectReply: true), isFalse);
    expect(canDispatchMobileAlert('decisions', kind: 'task_review'), isFalse);
    expect(canDispatchMobileAlert('focus', kind: 'task_review'), isTrue);
    expect(canDispatchMobileAlert('focus', kind: 'direct_reply', isDirectReply: true), isTrue);
    expect(canDispatchMobileAlert('focus', kind: 'message', isDirectReply: false), isFalse);
    expect(canDispatchMobileAlert('all', kind: 'message', proactive: true), isTrue);
  });
}
