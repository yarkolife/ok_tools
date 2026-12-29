"""Admin interface for running management commands."""

from django.contrib import admin
from django.shortcuts import render, redirect
from django.contrib import messages
from django.core.management import call_command
from django.utils.translation import gettext_lazy as _
from django.urls import reverse
from django.utils.html import format_html
from io import StringIO
import logging

from media_files.tasks import (
    run_auto_scan_task,
    run_scan_video_storage_task,
    run_sync_licenses_videos_task,
    run_link_orphan_licenses_task,
    run_cleanup_playout_task,
    run_find_duplicates_task,
    run_cleanup_duplicates_task,
)


logger = logging.getLogger('django')


class SystemManagementAdmin:
    """
    Pseudo-admin for system management commands.
    
    Provides a UI to run management commands without terminal access.
    """
    
    def has_add_permission(self, request):
        return False
    
    def has_change_permission(self, request, obj=None):
        return request.user.is_staff
    
    def has_delete_permission(self, request, obj=None):
        return False
    
    def has_module_permission(self, request):
        return request.user.is_staff


def system_management_view(request):
    """View for running system management commands."""
    
    user = request.user
    may_run = user.has_perm('media_files.change_videofile') or user.has_perm('media_files.change_storagelocation')
    may_look = may_run or user.has_perm('media_files.view_videofile') or user.has_perm(
        'media_files.view_storagelocation')
    if not (may_run if request.method == 'POST' else may_look):
        messages.error(request, _('Permission denied'))
        return redirect('admin:index')
    
    # Handle command execution
    if request.method == 'POST':
        command = request.POST.get('command')
        options = {}
        
        # Parse command-specific options
        if command == 'scan_video_storage':
            storage_id = request.POST.get('storage_id')
            if storage_id:
                options['storage_id'] = int(storage_id)
            else:
                options['all'] = True
            if request.POST.get('force'):
                options['force'] = True
            if request.POST.get('strict_check'):
                options['strict_check'] = True
            if request.POST.get('calculate_checksum'):
                options['calculate_checksum'] = True
            if request.POST.get('skip_metadata'):
                options['skip_metadata'] = True
            if request.POST.get('delete_missing'):
                options['delete_missing'] = True
        
        elif command == 'auto_scan':
            if request.POST.get('force'):
                options['force'] = True
            if request.POST.get('strict_check'):
                options['strict_check'] = True
            if request.POST.get('calculate_checksums'):
                options['calculate_checksums'] = True
            if request.POST.get('skip_metadata'):
                options['skip_metadata'] = True
            storage_type = request.POST.get('storage_type')
            if storage_type:
                options['storage_type'] = storage_type
        
        elif command == 'sync_licenses_videos':
            if request.POST.get('dry_run'):
                options['dry_run'] = True
            if request.POST.get('force_sync_duration'):
                options['force_sync_duration'] = True
            number = request.POST.get('number')
            if number:
                options['number'] = int(number)
        
        elif command == 'link_orphan_licenses':
            if request.POST.get('dry_run'):
                options['dry_run'] = True
            if request.POST.get('scan_first'):
                options['scan_first'] = True
                # Add scan options if scan_first is enabled
                if request.POST.get('force_scan'):
                    options['force_scan'] = True
                if request.POST.get('strict_check_scan'):
                    options['strict_check_scan'] = True
                if request.POST.get('skip_metadata_scan'):
                    options['skip_metadata_scan'] = True
            number = request.POST.get('number')
            if number:
                options['number'] = int(number)
        
        elif command == 'cleanup_playout':
            if request.POST.get('dry_run'):
                options['dry_run'] = True
            if request.POST.get('check_attributes'):
                options['check_attributes'] = True
            if request.POST.get('check_locks'):
                options['check_locks'] = True
            older_than = request.POST.get('older_than', '7')
            options['older_than'] = int(older_than)
            storage_id = request.POST.get('storage_id')
            if storage_id:
                options['storage_id'] = int(storage_id)
        
        elif command == 'find_duplicates':
            # Map UI options to actual command parameters
            if request.POST.get('output_format') == 'json':
                options['json'] = True
            storage_type = request.POST.get('storage_type')
            if storage_type:
                options['storage_type'] = storage_type
            # Note: find_duplicates doesn't have number or min_duplicates parameters
        
        elif command == 'cleanup_duplicates':
            if request.POST.get('dry_run'):
                options['dry_run'] = True
            storage_type = request.POST.get('storage_type')
            if storage_type:
                options['storage_type'] = storage_type
            number = request.POST.get('number')
            if number:
                options['number'] = int(number)
        
        # Commands that remove video records or files need the right to delete
        # videos; staff without it may still run scans and dry runs.
        deletes = options.get('delete_missing') or (
            command in ('cleanup_playout', 'cleanup_duplicates') and not options.get('dry_run'))
        if deletes and not request.user.has_perm('media_files.delete_videofile'):
            messages.error(request, _('You do not have permission to delete videos.'))
            return redirect('admin:media_files_system_management')

        # Execute command via Celery task
        try:
            task = None
            
            # Map commands to Celery tasks
            if command == 'scan_video_storage':
                task = run_scan_video_storage_task.delay(**options)
            elif command == 'auto_scan':
                task = run_auto_scan_task.delay(**options)
            elif command == 'sync_licenses_videos':
                task = run_sync_licenses_videos_task.delay(**options)
            elif command == 'link_orphan_licenses':
                task = run_link_orphan_licenses_task.delay(**options)
            elif command == 'cleanup_playout':
                task = run_cleanup_playout_task.delay(**options)
            elif command == 'find_duplicates':
                task = run_find_duplicates_task.delay(**options)
            elif command == 'cleanup_duplicates':
                task = run_cleanup_duplicates_task.delay(**options)
            else:
                messages.error(request, f'❌ {_("Unknown command")}: {command}')
                logger.error(f'Unknown command: {command}')
                return redirect('admin:media_files_system_management')
            
            if task:
                # Create link to task results
                task_results_url = reverse('admin:django_celery_results_taskresult_changelist')
                task_results_url += f'?task_id__exact={task.id}'
                
                message = format_html(
                    '<svg class="icon-svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" width="16" height="16" stroke-linecap="round" stroke-linejoin="round" style="vertical-align: text-bottom;"><polyline points="20 6 9 17 4 12"></polyline></svg> {}! {}: <strong>{}</strong>. {}<br>'
                    '<a href="{}" target="_blank">{} →</a>',
                    _("Task queued successfully"),
                    _("Task ID"),
                    task.id,
                    _("The command is running in the background. Check task results for progress."),
                    task_results_url,
                    _("View Task Results")
                )
                messages.success(request, message)
                
                logger.info(
                    f'User {request.user.username} queued Celery task: {command} '
                    f'(task_id={task.id}) with options: {options}'
                )
            
        except Exception as e:
            messages.error(request, f'❌ {_("Error queueing task")}: {str(e)}')
            logger.error(f'Error queueing task {command}: {str(e)}', exc_info=True)
    
    # Get list of available storage locations for dropdowns
    from media_files.models import StorageLocation
    storages = StorageLocation.objects.filter(is_active=True)
    playout_storages = storages.filter(storage_type='PLAYOUT')
    
    context = {
        'title': _('System Management'),
        'storages': storages,
        'playout_storages': playout_storages,
        'site_header': admin.site.site_header,
        'site_title': admin.site.site_title,
        'has_permission': True,
    }
    
    return render(request, 'admin/system_management.html', context)
