"""Run only synthetic checks in a fresh source-only sandbox, including real MCP stdio."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
SUITES = ('readers', 'store', 'check_unit', 'commit_unit', 'diff_unit', 'doctor_unit',
          'export_unit', 'graph_unit', 'lint_unit', 'preview_unit', 'scenario_unit',
          'screen_unit', 'smoke_unit', 'validate_unit','simulation_unit','st_unit','diagram_unit','blocks_unit','native_unit','topology_unit','advanced_unit','logic_unit','existing_unit','assets_unit','equipment_unit','reports_unit','periods_unit','matrix_unit','existing_reports_unit','workspace_unit','design_unit','pens_unit','pen_preview_unit','online_unit','source_unit','pages_unit','transfer_unit','routes_unit','replay_unit','multitrend_unit','eventlog_unit','signal_archives_unit','alarm_input_unit','alarm_summary_unit','event_context_unit','totals_unit','display_unit','widget_pair_unit','report_wires_unit','alignment_unit','excursions_unit','task_statistics_unit','scale_unit','analog_unit','scale_check_unit','scale_template_unit','modbus_map_unit','modbus_table_unit','pen_style_unit','trend_review_unit','profiles_unit','cycles_unit','scale_message_unit','archive_health_unit','scale_labels_unit','alarm_check_unit','packets_unit','archive_check_unit','feedback_unit','counter_review_unit','layout_review_unit','screen_grid_unit','pair_suggest_unit','pattern_unit','formula_unit','filter_review_unit','live_filter_unit','popup_unit','trend_compare_unit','repeats_unit','table_unit','theme_unit','interval_unit','change_unit','live_matrix_unit','processing_unit','native_map_unit','address_review_unit','defaults_unit','transfer_settings_unit','editor_profiles_unit','journal_unit','journal_settings_unit','pinned_time_unit','save_matrix_unit','alarm_objects_unit','expect_objects_unit','active_objects_unit','append_unit','new_panel_unit','station_matrix_unit','template_archive_unit','archive_window_unit','instance_link_unit','archive_paths_unit','archive_preset_unit','report_provider_unit','joint_states_unit','archive_range_unit','save_archive_unit','screen_report_unit','instance_archives_unit','instance_map_unit','quality_unit','instance_evidence_unit','instance_matrix_unit','object_overlap_unit','event_history_unit','archive_trends_unit','coverage_snapshot_unit','screen_owner_unit','route_diff_unit','diagram_diff_unit','logic_vectors_unit','sequence_unit','duty_unit','bench_ready_unit','receipt_unit','event_edges_unit','axis_unit','split_unit','logic_table_unit','archive_find_unit','link_review_unit','archive_pair_unit','group_duty_unit','workflow_unit')


def main():
    if not __debug__ or os.environ.get('PYTHONOPTIMIZE'):
        raise RuntimeError('Enable Python assertions before running the tests')
    if sys.platform != 'win32':
        raise RuntimeError('The offline editor uses Windows file locks. Run on Windows x64.')
    with tempfile.TemporaryDirectory(prefix='mcp-synthetic-') as tmp:
        temp = Path(tmp).resolve()
        readme = ROOT / 'README.md'
        if readme.resolve() != readme or not readme.is_file() or readme.stat().st_nlink != 1:
            raise RuntimeError('Expected an independent README.md')
        shutil.copyfile(readme, temp / readme.name)
        for folder in ('outputs', 'work/dev8', 'work/dev8/host'):
            source = ROOT / folder
            dest = temp / folder
            dest.mkdir(parents=True)
            for file in source.iterdir():
                if file.suffix != '.py' and file.name not in {
                        'example.json', 'reserve.json', 'validation-errors.json',
                        'report_example.json','Matrix.cs','matrix_example.json','ExistingReports.cs','FilterProof.cs','report_patch_example.json','Periods.cs','PeriodExport.cs','Reports.cs','Assets.cs','Library.cs','Advanced.cs','Topology.cs','Native.cs','Pens.cs','PenSize.cs','SignalArchive.cs','Analog.cs','ReportWires.cs','DisplaySwap.cs','AlarmInput.cs','Design.cs','DesignBench.cs','Graph.cs','lad_example.json','fbd_timers.json','fbd_counters.json','lad_blocks.json','patch_count.json','patch_lad.json','patch_pulse.json','fbd_example.json','lad_edit.json','fbd_edit.json',
                        'Structured.cs','st_channels.json','st_example.json','Simulation.cs','Program.cs', 'Probe.csproj', 'setup.ps1'}:
                    continue
                if file.resolve() != file or not file.is_file() or file.stat().st_nlink != 1:
                    raise RuntimeError('Unexpected source entry: ' + file.name)
                shutil.copyfile(file, dest / file.name)
        scripts = temp / 'work/dev8'
        env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1', PYTHONPATH='')
        env.pop('MS4D_TRUSTED_TEST_HOST',None)
        env.pop('MS4D_DIAGNOSTIC_PROFILE',None)
        for name in SUITES:
            print('Testing', name, flush=True)
            subprocess.run([sys.executable, '-B', str(scripts / ('test_' + name + '.py'))],
                           cwd=temp, env=env, check=True, timeout=120)
            assert not (scripts / 'lab').exists()
        print('PASS:', len(SUITES), 'synthetic suites, no installed lab required')


if __name__ == '__main__':
    main()
