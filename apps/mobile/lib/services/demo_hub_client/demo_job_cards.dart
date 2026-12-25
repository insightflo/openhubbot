part of '../demo_hub_client.dart';

extension _DemoJobCardsPart on DemoHubApiClient {
  int _demoJobIndex(int jobId) {
    final index = _hubBotJobs.indexWhere((job) => job.id == jobId);
    if (index >= 0) return index;
    throw HubApiException(
      _t('작업을 찾을 수 없습니다.', 'Job not found.'),
      statusCode: 404,
    );
  }

  /// Chat cards for the demo jobs. The running one shows a detour until the
  /// person says it is fine.
  List<HubBotJobCard> _demoJobCards() => <HubBotJobCard>[
    for (final job in _hubBotJobs) _demoJobCard(job),
  ];

  HubBotJobCard _demoJobCard(HubBotJob job) {
    final accepted = _demoAcceptedJobIds.contains(job.id);
    final titles = job.isActive || job.normalizedStatus == 'cancelled'
        ? <String>[
            _t('이번 주 변경 사항 모으기', 'Gather this week’s changes'),
            _t('테스트 결과 확인하기', 'Check the test results'),
            _t('체크리스트 초안 쓰기', 'Draft the checklist'),
            _t('빠진 항목 확인하기', 'Look for gaps'),
          ]
        : <String>[
            _t('지연 기록 모으기', 'Collect the latency logs'),
            _t('원인별로 나누기', 'Group them by cause'),
            _t('요약 쓰기', 'Write the summary'),
          ];
    final done = job.normalizedStatus == 'completed' ? titles.length : 2;
    final firstInRoom = _messages.where((m) => m.roomId == job.roomId);
    return HubBotJobCard(
      id: job.id,
      status: job.normalizedStatus,
      title: job.title,
      request: job.prompt,
      requestMessageId: firstInRoom.isEmpty ? 0 : firstInRoom.first.id,
      roomId: job.roomId,
      createdAt: job.createdAt,
      startedAt: job.startedAt,
      finishedAt: job.finishedAt,
      steps: <HubBotJobStep>[
        for (var index = 0; index < titles.length; index++)
          HubBotJobStep(
            title: titles[index],
            status: index < done
                ? 'completed'
                : (index == done ? 'in_progress' : 'pending'),
            detail: index == done && job.isActive ? job.progressDetail : '',
          ),
      ],
      progressDetail: job.progressDetail,
      notes: job.steeringNotes,
      direction: !job.isActive
          ? HubBotJobDirection.onRequest
          : (accepted
                ? HubBotJobDirection.accepted
                : HubBotJobDirection.offRequest),
      directionNote: job.isActive
          ? _t(
              '지난주 변경 사항까지 함께 살펴보고 있어요.',
              'It is also going through last week’s changes.',
            )
          : '',
      resultSummary: job.resultSummary,
      error: job.error,
    );
  }
}
