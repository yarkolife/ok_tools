"""URL configuration for Tools module."""

from . import api
from . import editor_api
from . import jobs_api
from . import library_api
from . import reel_post_views
from . import reels_api
from . import title_sets_api
from . import titles_api
from . import views
from .services import jobs
from django.urls import path


app_name = 'tools'

urlpatterns = [
    # UI views
    path('', views.ToolsIndexView.as_view(), name='index'),
    path('auftraege/', jobs_api.JobsView.as_view(), name='jobs'),
    path('media/<path:relpath>/', views.tools_media_stream, name='media_stream'),
    path('slideshow/<int:project_id>/output/stream/', views.slideshow_output_stream, name='slideshow_output_stream'),
    path('slideshow/<int:project_id>/preview/stream/', views.slideshow_preview_stream, name='slideshow_preview_stream'),
    path('slideshow/<int:project_id>/layer/<str:what>/', views.slideshow_layer, name='slideshow_layer'),
    path('slideshow/', views.SlideshowListView.as_view(), name='slideshow_list'),
    path('slideshow/create/', views.SlideshowCreatorView.as_view(), name='slideshow_create'),
    path('slideshow/<int:project_id>/', views.SlideshowDetailView.as_view(), name='slideshow_detail'),
    path('slideshow/<int:project_id>/edit/', views.SlideshowCreatorView.as_view(), name='slideshow_edit'),

    # Audio normalize tool (jobs + new)
    path('audio-normalize/', jobs_api.OldListView.as_view(kind='sound'), name='audio_normalize'),
    path('audio-normalize/new/', views.AudioNormalizeView.as_view(), name='audio_normalize_new'),
    path('audio-normalize/<int:job_id>/', views.AudioNormalizeJobDetailView.as_view(), name='audio_normalize_job_detail'),

    # Reel studio tool (external OKMQ reel renderer)
    path('reel-studio/', reels_api.ReelListView.as_view(), name='reel_studio'),
    path('reel-studio/<int:number>/', reels_api.ReelEditView.as_view(), name='reel_edit'),
    path('reel-studio/output/<str:filename>/', views.reel_output_stream, name='reel_output_stream'),
    path('reel-studio/public-output/<str:filename>/', views.reel_public_output_stream, name='reel_public_output_stream'),
    path('reel-posts/freigeben/<str:token>/', reel_post_views.reel_post_approve, name='reel_post_approve'),

    # Video render tool (select + deep link)
    path('video-render/', titles_api.SelectView.as_view(), name='video_render_select'),
    path('titles/batch/', titles_api.BatchView.as_view(), name='titles_batch'),
    path('titles/sets/', title_sets_api.SetsView.as_view(), name='titles_sets'),
    path('titles/sets/<int:pk>/', title_sets_api.SetView.as_view(), name='titles_set'),
    path('titles/sets/<int:pk>/picture/', title_sets_api.SetPictureView.as_view(), name='titles_set_picture'),
    path('titles/clips/', title_sets_api.ClipsView.as_view(), name='titles_clips'),
    path('titles/clips/<int:pk>/', title_sets_api.ClipView.as_view(), name='titles_clip'),
    path('titles/many/', titles_api.ManyView.as_view(), name='titles_many'),
    path('titles/looks/<slug:look>/', titles_api.LookView.as_view(), name='titles_look'),
    path('video-render/<int:video_id>/', titles_api.TitlesView.as_view(), name='video_render'),
    path('titles/<int:number>/', titles_api.TitlesView.as_view(), name='titles_editor'),
    path('titles/<int:number>/draw/', titles_api.DrawView.as_view(), name='titles_draw'),
    path('titles/<int:number>/save/', titles_api.SaveView.as_view(), name='titles_save'),
    path('titles/<int:number>/frame/', titles_api.FrameView.as_view(), name='titles_frame'),
    path('titles/<int:number>/strip/', titles_api.StripView.as_view(), name='titles_strip'),
    path('titles/<int:number>/sample/', titles_api.SampleView.as_view(), name='titles_sample'),
    path('titles/<int:number>/place/', titles_api.PlaceView.as_view(), name='titles_place'),
    path('titles/<int:number>/readable/', titles_api.ReadableView.as_view(), name='titles_readable'),
    path('titles/<int:number>/render/', titles_api.RenderView.as_view(), name='titles_render'),
    path('titles/<int:number>/state/', titles_api.StateView.as_view(), name='titles_state'),
    path('video-render/jobs/', jobs_api.OldListView.as_view(kind='video'), name='video_render_jobs'),
    
    # API endpoints
    path('api/slideshow/create/', editor_api.CreateView.as_view(), name='api_create'),
    path('api/slideshow/<int:project_id>/upload-media/', editor_api.UploadMediaView.as_view(), name='api_upload_media'),
    path('api/slideshow/<int:project_id>/music/', editor_api.MusicView.as_view(), name='api_upload_audio'),
    path('api/slideshow/<int:project_id>/settings/', editor_api.SettingsView.as_view(), name='api_update_settings'),
    path('api/slideshow/<int:project_id>/generate/', editor_api.GenerateView.as_view(), name='api_generate'),
    path('api/slideshow/<int:project_id>/download/', api.DownloadSlideshowView.as_view(), name='api_download'),
    path('api/slideshow/<int:project_id>/', api.DeleteProjectView.as_view(), name='api_delete'),
    path('api/slideshow/<int:project_id>/copy/', api.CopySlideshowProjectView.as_view(), name='api_copy'),
    path('api/slideshow/<int:project_id>/order/', editor_api.OrderView.as_view(), name='api_update_order'),
    path('api/slideshow/<int:project_id>/add-library-media/', editor_api.LibraryMediaView.as_view(), name='api_add_library_media'),
    path('api/slideshow/<int:project_id>/add-library-audio/', editor_api.LibraryMusicView.as_view(), name='api_add_library_audio'),
    path('api/slideshow/<int:project_id>/state/', editor_api.StateView.as_view(), name='api_state'),
    path('api/slideshow/<int:project_id>/lock/', editor_api.LockView.as_view(), name='api_lock'),
    path('api/slideshow/<int:project_id>/duration/', editor_api.DurationView.as_view(), name='api_duration'),
    path('api/slideshow/<int:project_id>/slide/<int:slide_id>/', editor_api.SlideView.as_view(), name='api_slide'),
    path('api/slideshow/<int:project_id>/slide/<int:slide_id>/picture/', editor_api.TitlePictureView.as_view(), name='api_title_picture'),
    path('api/slideshow/<int:project_id>/title/', editor_api.TitleSlideView.as_view(), name='api_title'),
    path('api/slideshow/<int:project_id>/remove/', editor_api.RemoveView.as_view(), name='api_remove'),
    path('api/slideshow/<int:project_id>/restore/', editor_api.RestoreView.as_view(), name='api_restore'),
    path('api/slideshow/<int:project_id>/make-library/', editor_api.MakeLibraryView.as_view(), name='api_make_library'),
    path('api/slideshow/<int:project_id>/preview/', editor_api.PreviewView.as_view(), name='api_preview'),

    # Library endpoints
    path('api/library/audio/', api.LibraryAudioListView.as_view(), name='api_library_audio'),
    path('api/library/media/', api.LibraryMediaListView.as_view(), name='api_library_media'),
    path('api/library/media/upload/', api.UploadLibraryMediaView.as_view(), name='api_upload_library_media'),
    path('api/library/media/<int:media_id>/', api.DeleteLibraryMediaView.as_view(), name='api_delete_library_media'),
    path('api/library/audio/<int:audio_id>/', api.DeleteLibraryAudioView.as_view(), name='api_delete_library_audio'),
    path('api/library/audio/upload/', library_api.LibraryAudioUploadView.as_view(), name='api_upload_library_audio'),
    path('api/library/<str:kind>/folders/', library_api.LibraryFoldersView.as_view(), name='api_library_folders'),
    path('api/library/<str:kind>/folders/<int:folder_id>/', library_api.LibraryFolderView.as_view(), name='api_library_folder'),
    path('api/library/<str:kind>/move/', library_api.LibraryMoveView.as_view(), name='api_library_move'),
    path('api/library/<str:kind>/bulk-delete/', library_api.LibraryBulkDeleteView.as_view(), name='api_library_bulk_delete'),

    # Audio normalize API
    path('api/audio-normalize/presets/', api.AudioPresetsView.as_view(), name='api_audio_presets'),
    path('api/audio-normalize/media-files/', api.MediaFilesByNumberView.as_view(), name='api_audio_media_files'),
    path('api/audio-normalize/create/', api.CreateAudioNormalizeJobView.as_view(), name='api_audio_create'),
    path('api/audio-normalize/<int:job_id>/analyze/', api.AnalyzeOnlyView.as_view(), name='api_audio_analyze'),
    path('api/audio-normalize/<int:job_id>/start/', api.StartNormalizeView.as_view(), name='api_audio_start'),
    path('api/audio-normalize/<int:job_id>/status/', api.AudioJobStatusView.as_view(), name='api_audio_status'),
    path('api/audio-normalize/<int:job_id>/waveform/', api.AudioWaveformView.as_view(), name='api_audio_waveform'),
    path('api/audio-normalize/<int:job_id>/stream-output/', api.StreamOutputView.as_view(), name='api_audio_stream_output'),
    path('api/audio-normalize/<int:job_id>/download/', api.DownloadNormalizedView.as_view(), name='api_audio_download'),
    path('api/audio-normalize/<int:job_id>/', api.DeleteAudioJobView.as_view(), name='api_audio_delete'),

    # Reel studio API
    path('api/reel-studio/<int:number>/', reels_api.ReelStateView.as_view(), name='api_reel'),
    path('api/reel-studio/<int:number>/strip/', reels_api.ReelStripView.as_view(), name='api_reel_strip'),
    path('api/reel-studio/<int:number>/part/', reels_api.ReelPartView.as_view(), name='api_reel_part'),
    path('api/reel-studio/<int:number>/hooks/', reels_api.ReelActionView.as_view(action='hooks'), name='api_reel_hooks'),
    path('api/reel-studio/<int:number>/render/', reels_api.ReelActionView.as_view(action='render'), name='api_reel_render'),
    path('api/reel-studio/<int:number>/restore/', reels_api.ReelActionView.as_view(action='restore'), name='api_reel_restore'),
    path('api/reel-studio/<int:number>/discard/', reels_api.ReelActionView.as_view(action='discard'), name='api_reel_discard'),
    path('api/reel-studio/<int:number>/suggestions/', reels_api.ReelSuggestionsView.as_view(), name='api_reel_suggestions'),
    path('api/reels/cta/', api.ReelCtaView.as_view(), name='api_reel_cta'),

    # Jobs
    path('api/jobs/<str:key>/repeat/', jobs_api.JobActionView.as_view(action=jobs.repeat), name='api_job_repeat'),
    path('api/jobs/<str:key>/cancel/', jobs_api.JobActionView.as_view(action=jobs.cancel), name='api_job_cancel'),
    path('api/jobs/<str:key>/settle/', jobs_api.JobActionView.as_view(action=jobs.settle), name='api_job_settle'),

    # Video render API
    path('api/video-render/search/', api.VideoRenderSearchView.as_view(), name='api_video_render_search'),
    path('api/video-render/upload/', api.VideoRenderUploadView.as_view(), name='api_video_render_upload'),
]
