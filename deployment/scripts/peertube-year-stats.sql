-- Media library numbers of one year for the year in review (rueckblick).
--
-- Run on the PeerTube database (read only), e.g. on the PeerTube host:
--   docker exec -i peertube_postgres sh -c 'psql -U $POSTGRES_USER -d peertube -Atq -v year=2026 -v channel=okmq' \
--     < peertube-year-stats.sql > mediathek-2026.json
-- then on the OK-Tools host:
--   docker exec -i oktools_web python manage.py rueckblick_mediathek 2026 < mediathek-2026.json
--
-- Per video of the channel, sums only: views in the year (one per viewer
-- session, localVideoViewer), seconds watched and views with a watch time of
-- at least 90 % of the length ("to the end"). Nothing about the viewers.
\set ON_ERROR_STOP on
set timezone = 'Europe/Berlin';
select json_build_object(
  'source', 'PeerTube channel ' || :'channel',
  'year', :year,
  'until', to_char(now(), 'YYYY-MM-DD"T"HH24:MI:SSOF'),
  'completed_rule', 'watch time at least 90 % of the length',
  'videos', coalesce(json_agg(json_build_object(
      'uuid', v.uuid, 'duration', v.duration, 'views_total', v.views,
      'viewers', s.viewers, 'watch_seconds', s.watch_seconds, 'completed', s.completed)), '[]'::json))
from video v
join actor a on a."videoChannelId" = v."channelId" and a."preferredUsername" = :'channel'
join lateral (
  select count(*) viewers, coalesce(sum(l."watchTime"), 0) watch_seconds,
         count(*) filter (where v.duration > 0 and l."watchTime" >= 0.9 * v.duration) completed
  from "localVideoViewer" l
  where l."videoId" = v.id
    and l."startDate" >= make_date(:year, 1, 1)
    and l."startDate" < make_date(:year + 1, 1, 1)) s on true
where s.viewers > 0;
