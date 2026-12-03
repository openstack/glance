# Copyright 2018 Red Hat, Inc.
# All Rights Reserved.
#
#    Licensed under the Apache License, Version 2.0 (the "License"); you may
#    not use this file except in compliance with the License. You may obtain
#    a copy of the License at
#
#         http://www.apache.org/licenses/LICENSE-2.0
#
#    Unless required by applicable law or agreed to in writing, software
#    distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
#    WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
#    License for the specific language governing permissions and limitations
#    under the License.

from unittest import mock

from glance_store._drivers import filesystem
from oslo_config import cfg
from oslo_utils import units

from glance.async_.flows._internal_plugins import web_download
from glance.async_.flows import api_image_import
import glance.common.exception
import glance.common.scripts.utils as script_utils
from glance.common import utils as common_utils
import glance.context
from glance import domain
import glance.tests.utils as test_utils

CONF = cfg.CONF


TENANT1 = '6838eb7b-6ded-434a-882c-b344c77fe8df'


class TestWebDownloadTask(test_utils.BaseTestCase):

    def setUp(self):
        super(TestWebDownloadTask, self).setUp()

        self.config(node_staging_uri='/tmp/staging')
        self.image_repo = mock.MagicMock()
        self.image_id = mock.MagicMock()
        self.uri = mock.MagicMock()
        self.task_factory = domain.TaskFactory()

        task_input = {
            "import_req": {
                'method': {
                    'name': 'web_download',
                    'uri': 'http://cloud.foo/image.qcow2'
                }
            }
        }
        task_ttl = CONF.task.task_time_to_live

        self.task_type = 'import'
        request_id = 'fake_request_id'
        user_id = 'fake_user'
        self.context = glance.context.RequestContext(project_id=TENANT1,
                                                     auth_token='token')
        self.task = self.task_factory.new_task(self.task_type, TENANT1,
                                               self.image_id, user_id,
                                               request_id,
                                               task_time_to_live=task_ttl,
                                               task_input=task_input)

        self.task_id = self.task.task_id
        self.action_wrapper = api_image_import.ImportActionWrapper(
            self.image_repo, self.image_id, self.task_id)
        self.web_download_task = web_download._WebDownload(
            self.context, self.task.task_id, self.task_type, self.uri,
            self.action_wrapper, ['foo'])
        self.image_repo.get.return_value = mock.MagicMock(
            extra_properties={'os_glance_import_task': self.task_id})

    @mock.patch.object(filesystem.Store, 'add')
    def test_web_download(self, mock_add):
        with mock.patch.object(script_utils,
                               'get_image_data_iter') as mock_iter:
            mock_add.return_value = ["path", 4]
            data_mock = mock.MagicMock()
            data_mock.headers = {}
            mock_iter.return_value = (data_mock, 0)
            self.assertEqual(self.web_download_task.execute(), "path")
            mock_add.assert_called_once_with(self.image_id,
                                             data_mock, 0)

    @mock.patch.object(filesystem.Store, 'add')
    def test_web_download_with_content_length(self, mock_add):
        with mock.patch.object(script_utils,
                               'get_image_data_iter') as mock_iter:
            data_mock = mock.MagicMock()
            data_mock.headers = {'content-length': '4'}
            mock_iter.return_value = (data_mock, 4)
            mock_add.return_value = ["path", 4]
            self.assertEqual(self.web_download_task.execute(), "path")
            mock_add.assert_called_once_with(self.image_id,
                                             data_mock, 4)

    @mock.patch.object(filesystem.Store, 'add')
    def test_web_download_with_invalid_content_length(self, mock_add):
        with mock.patch.object(script_utils,
                               'get_image_data_iter') as mock_iter:
            data_mock = mock.MagicMock()
            data_mock.headers = {'content-length': "not_valid"}
            mock_iter.return_value = (data_mock, 0)
            mock_add.return_value = ["path", 4]
            self.assertEqual(self.web_download_task.execute(), "path")
            mock_add.assert_called_once_with(self.image_id,
                                             data_mock, 0)

    @mock.patch.object(filesystem.Store, 'add')
    def test_web_download_fails_when_data_size_different(self, mock_add):
        with mock.patch.object(script_utils,
                               'get_image_data_iter') as mock_iter:
            data_mock = mock.MagicMock()
            data_mock.headers = {'content-length': '4'}
            mock_iter.return_value = (data_mock, 4)
            mock_add.return_value = ["path", 3]
            self.assertRaises(
                glance.common.exception.ImportTaskError,
                self.web_download_task.execute)

    @mock.patch('glance.quota.keystone.enforce_image_staging_total')
    @mock.patch.object(filesystem.Store, 'add')
    def test_web_download_enforces_stage_quota_before_write(
            self, mock_add, mock_enforce_quota):
        image_size = 2 * units.Mi
        with mock.patch.object(script_utils,
                               'get_image_data_iter') as mock_iter:
            data_mock = mock.MagicMock()
            mock_iter.return_value = (data_mock, image_size)
            mock_add.return_value = ["path", image_size]

            self.assertEqual(self.web_download_task.execute(), "path")

            mock_enforce_quota.assert_called_once_with(
                self.context, self.context.owner, delta=2)
            mock_add.assert_called_once_with(
                self.image_id, data_mock, image_size)

    @mock.patch('glance.quota.keystone.enforce_image_staging_total')
    @mock.patch.object(filesystem.Store, 'add')
    def test_web_download_rejects_known_size_over_stage_quota(
            self, mock_add, mock_enforce_quota):
        mock_enforce_quota.side_effect = glance.common.exception.LimitExceeded
        with mock.patch.object(script_utils,
                               'get_image_data_iter') as mock_iter:
            mock_iter.return_value = (mock.MagicMock(), 2 * units.Mi)

            self.assertRaises(glance.common.exception.LimitExceeded,
                              self.web_download_task.execute)

            mock_add.assert_not_called()

    @mock.patch('glance.quota.keystone.enforce_image_staging_total')
    @mock.patch.object(filesystem.Store, 'add')
    def test_web_download_checks_unknown_size_after_write(
            self, mock_add, mock_enforce_quota):
        bytes_written = 3 * units.Mi
        with mock.patch.object(script_utils,
                               'get_image_data_iter') as mock_iter:
            mock_iter.return_value = (mock.MagicMock(), 0)
            mock_add.return_value = ["path", bytes_written]

            self.assertEqual(self.web_download_task.execute(), "path")

            mock_enforce_quota.assert_called_once_with(
                self.context, self.context.owner, delta=3)
            mock_add.assert_called_once()

    @mock.patch('glance.quota.keystone.enforce_image_staging_total')
    @mock.patch.object(filesystem.Store, 'add')
    def test_web_download_rejects_unknown_size_over_stage_quota(
            self, mock_add, mock_enforce_quota):
        mock_enforce_quota.side_effect = glance.common.exception.LimitExceeded
        with mock.patch.object(script_utils,
                               'get_image_data_iter') as mock_iter:
            mock_iter.return_value = (mock.MagicMock(), 0)
            mock_add.return_value = ["path", 3 * units.Mi]

            self.assertRaises(glance.common.exception.LimitExceeded,
                              self.web_download_task.execute)

            mock_add.assert_called_once()
            self.assertEqual("path", self.web_download_task._path)

            with mock.patch(
                    'glance.async_.flows._internal_plugins.'
                    'base_download.store_api') as mock_store_api:
                self.web_download_task.revert(None)

            mock_store_api.delete_from_backend.assert_called_once_with(
                "path")

    def test_web_download_failed(self):
        with mock.patch.object(script_utils,
                               "get_image_data_iter") as mock_iter:
            mock_iter.side_effect = glance.common.exception.NotFound
            self.assertRaises(glance.common.exception.NotFound,
                              self.web_download_task.execute)

    @mock.patch.object(filesystem.Store, 'add')
    def test_web_download_check_content_length(self, mock_add):
        with mock.patch.object(script_utils,
                               'get_image_data_iter') as mock_iter:
            mock_add.return_value = ["path", 4]
            data_mock = mock.MagicMock()
            data_mock.headers = {'content-length': '4'}
            mock_iter.return_value = (data_mock, 4)
            self.assertEqual(self.web_download_task.execute(), "path")
            mock_add.assert_called_once_with(self.image_id,
                                             data_mock, 4)

    @mock.patch.object(filesystem.Store, 'add')
    def test_web_download_invalid_content_length(self, mock_add):
        with mock.patch.object(script_utils,
                               'get_image_data_iter') as mock_iter:
            mock_add.return_value = ["path", 4]
            data_mock = mock.MagicMock()
            data_mock.headers = {'content-length': 'not_valid'}
            mock_iter.return_value = (data_mock, 0)
            self.assertEqual(self.web_download_task.execute(), "path")
            mock_add.assert_called_once_with(self.image_id,
                                             data_mock, 0)

    @mock.patch.object(filesystem.Store, 'add')
    def test_web_download_wrong_content_length(self, mock_add):
        with mock.patch.object(script_utils,
                               'get_image_data_iter') as mock_iter:
            mock_add.return_value = ["path", 2]
            data_mock = mock.MagicMock()
            data_mock.headers = {'content-length': '4'}
            mock_iter.return_value = (data_mock, 4)
            self.assertRaises(glance.common.exception.ImportTaskError,
                              self.web_download_task.execute)

    @mock.patch.object(filesystem.Store, 'add')
    @mock.patch('urllib.request.build_opener')
    def test_web_download_data_is_size_limited(self, mock_build_opener,
                                               mock_add):
        mock_response = mock.MagicMock()
        mock_response.headers = {'content-length': '4'}
        mock_opener = mock.MagicMock()
        mock_opener.open.return_value = mock_response
        mock_build_opener.return_value = mock_opener
        mock_add.return_value = ["path", 4]

        self.web_download_task.uri = 'http://example.com/image.qcow2'
        self.web_download_task.execute()

        data_arg = mock_add.call_args[0][1]
        self.assertIsInstance(data_arg, common_utils.LimitingReader)
        self.assertEqual(data_arg.limit, CONF.image_size_cap)
