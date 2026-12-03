# Copyright 2022 Red Hat, Inc.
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

import io
import socket
from unittest import mock
import urllib.error

from glance_store._drivers import filesystem
from oslo_config import cfg
from oslo_utils.fixture import uuidsentinel
from oslo_utils import units

from glance.async_.flows._internal_plugins import glance_download
from glance.async_.flows import api_image_import
from glance.common import exception
from glance.common import utils as common_utils
import glance.context
from glance import domain
import glance.tests.utils as test_utils

CONF = cfg.CONF


TENANT1 = '6838eb7b-6ded-434a-882c-b344c77fe8df'


class TestGlanceDownloadTask(test_utils.BaseTestCase):

    def setUp(self):
        super(TestGlanceDownloadTask, self).setUp()

        self.config(node_staging_uri='/tmp/staging')
        self.image_repo = mock.MagicMock()
        self.image_id = mock.MagicMock()
        self.uri = mock.MagicMock()
        self.task_factory = domain.TaskFactory()
        self.context = glance.context.RequestContext(project_id=TENANT1,
                                                     auth_token='token')
        task_input = {
            "import_req": {
                'method': {
                    'name': 'glance-download',
                    'glance_image_id': uuidsentinel.remote_image,
                    'glance_region': 'RegionTwo',
                    'glance_service_interface': 'public',
                }
            }
        }
        task_ttl = CONF.task.task_time_to_live

        self.task_type = 'import'
        request_id = 'fake_request_id'
        user_id = 'fake_user'
        self.task = self.task_factory.new_task(self.task_type, TENANT1,
                                               self.image_id, user_id,
                                               request_id,
                                               task_time_to_live=task_ttl,
                                               task_input=task_input)

        self.task_id = self.task.task_id
        self.action_wrapper = api_image_import.ImportActionWrapper(
            self.image_repo, self.image_id, self.task_id)
        self.image_repo.get.return_value = mock.MagicMock(
            extra_properties={'os_glance_import_task': self.task_id})

    @mock.patch('glance.common.utils.socket.getaddrinfo')
    @mock.patch.object(filesystem.Store, 'add')
    @mock.patch('glance.async_.utils.get_glance_endpoint')
    def test_glance_download(self, mock_gge, mock_add, mock_getaddrinfo):
        mock_getaddrinfo.return_value = [
            ('', '', '', '', ('93.184.216.34', 80))]
        mock_gge.return_value = 'https://other.cloud.foo/image'
        glance_download_task = glance_download._DownloadGlanceImage(
            self.context, self.task.task_id, self.task_type,
            self.action_wrapper, ['foo'],
            'RegionTwo', uuidsentinel.remote_image, 'public')
        with mock.patch('urllib.request') as mock_request:
            mock_opener = mock.MagicMock()
            mock_response = mock.MagicMock()
            mock_opener.open.return_value = mock_response
            mock_request.build_opener.return_value = mock_opener
            mock_add.return_value = ["path", 12345]
            self.assertEqual(glance_download_task.execute(12345), "path")
            mock_add.assert_called_once()
            call_args = mock_add.call_args[0]
            self.assertEqual(self.image_id, call_args[0])
            data_arg = call_args[1]
            self.assertIsInstance(data_arg, common_utils.LimitingReader)
            self.assertEqual(CONF.image_size_cap, data_arg.limit)
            self.assertIs(mock_response, data_arg.data.fd)
            self.assertEqual(0, call_args[2])
            mock_request.Request.assert_called_once_with(
                'https://other.cloud.foo/image/v2/images/%s/file' % (
                    uuidsentinel.remote_image),
                headers={'X-Auth-Token': self.context.auth_token})
            mock_request.build_opener.assert_called_once()
        mock_gge.assert_called_once_with(self.context, 'RegionTwo', 'public')

    @mock.patch('glance.common.utils.socket.getaddrinfo')
    @mock.patch.object(filesystem.Store, 'add')
    @mock.patch('glance.async_.utils.get_glance_endpoint')
    def test_glance_download_failed(self, mock_gge, mock_add,
                                    mock_getaddrinfo):
        mock_getaddrinfo.return_value = [
            ('', '', '', '', ('93.184.216.34', 80))]
        mock_gge.return_value = 'https://other.cloud.foo/image'
        glance_download_task = glance_download._DownloadGlanceImage(
            self.context, self.task.task_id, self.task_type,
            self.action_wrapper, ['foo'],
            'RegionTwo', uuidsentinel.remote_image, 'public')
        with mock.patch('urllib.request') as mock_request:
            mock_opener = mock.MagicMock()
            mock_opener.open.side_effect = urllib.error.HTTPError(
                '/file', 400, 'Test Fail', {}, None)
            mock_request.build_opener.return_value = mock_opener
            self.assertRaises(urllib.error.HTTPError,
                              glance_download_task.execute,
                              12345)
            mock_add.assert_not_called()
            mock_request.Request.assert_called_once_with(
                'https://other.cloud.foo/image/v2/images/%s/file' % (
                    uuidsentinel.remote_image),
                headers={'X-Auth-Token': self.context.auth_token})
        mock_gge.assert_called_once_with(self.context, 'RegionTwo', 'public')

    @mock.patch('urllib.request')
    @mock.patch('glance.async_.utils.get_glance_endpoint')
    def test_glance_download_no_glance_endpoint(self, mock_gge, mock_request):
        mock_gge.side_effect = glance.common.exception.GlanceEndpointNotFound(
            region='RegionTwo',
            interface='public')
        glance_download_task = glance_download._DownloadGlanceImage(
            self.context, self.task.task_id, self.task_type,
            self.action_wrapper, ['foo'],
            'RegionTwo', uuidsentinel.remote_image, 'public')
        self.assertRaises(glance.common.exception.GlanceEndpointNotFound,
                          glance_download_task.execute, 12345)
        mock_request.assert_not_called()

    @mock.patch('glance.common.utils.socket.getaddrinfo')
    @mock.patch.object(filesystem.Store, 'add')
    @mock.patch('glance.async_.utils.get_glance_endpoint')
    def test_glance_download_size_mismatch(self, mock_gge, mock_add,
                                           mock_getaddrinfo):
        mock_getaddrinfo.return_value = [
            ('', '', '', '', ('93.184.216.34', 80))]
        mock_gge.return_value = 'https://other.cloud.foo/image'
        glance_download_task = glance_download._DownloadGlanceImage(
            self.context, self.task.task_id, self.task_type,
            self.action_wrapper, ['foo'],
            'RegionTwo', uuidsentinel.remote_image, 'public')
        with mock.patch('urllib.request') as mock_request:
            mock_opener = mock.MagicMock()
            mock_response = mock.MagicMock()
            mock_opener.open.return_value = mock_response
            mock_request.build_opener.return_value = mock_opener
            mock_add.return_value = ["path", 1]
            self.assertRaises(glance.common.exception.ImportTaskError,
                              glance_download_task.execute, 12345)
            mock_add.assert_called_once()
            call_args = mock_add.call_args[0]
            self.assertEqual(self.image_id, call_args[0])
            self.assertIsInstance(call_args[1], common_utils.LimitingReader)
            self.assertIs(mock_response, call_args[1].data.fd)
            self.assertEqual(0, call_args[2])
            mock_request.Request.assert_called_once_with(
                'https://other.cloud.foo/image/v2/images/%s/file' % (
                    uuidsentinel.remote_image),
                headers={'X-Auth-Token': self.context.auth_token})
        mock_gge.assert_called_once_with(self.context, 'RegionTwo', 'public')

    @mock.patch('glance.quota.keystone.enforce_image_staging_total')
    @mock.patch('glance.common.utils.socket.getaddrinfo')
    @mock.patch.object(filesystem.Store, 'add')
    @mock.patch('glance.async_.utils.get_glance_endpoint')
    def test_glance_download_enforces_stage_quota_before_write(
            self, mock_gge, mock_add, mock_getaddrinfo, mock_enforce_quota):
        image_size = 2 * units.Mi
        mock_getaddrinfo.return_value = [
            ('', '', '', '', ('93.184.216.34', 80))]
        mock_gge.return_value = 'https://other.cloud.foo/image'
        glance_download_task = glance_download._DownloadGlanceImage(
            self.context, self.task.task_id, self.task_type,
            self.action_wrapper, ['foo'],
            'RegionTwo', uuidsentinel.remote_image, 'public')

        with mock.patch('urllib.request') as mock_request:
            mock_opener = mock.MagicMock()
            mock_opener.open.return_value = mock.MagicMock()
            mock_request.build_opener.return_value = mock_opener
            mock_add.return_value = ["path", image_size]

            self.assertEqual(glance_download_task.execute(image_size), "path")

            mock_enforce_quota.assert_called_once_with(
                self.context, self.context.owner, delta=2)
            mock_add.assert_called_once()

    @mock.patch('glance.quota.keystone.enforce_image_staging_total')
    @mock.patch('glance.common.utils.socket.getaddrinfo')
    @mock.patch.object(filesystem.Store, 'add')
    @mock.patch('glance.async_.utils.get_glance_endpoint')
    def test_glance_download_rejects_over_stage_quota(
            self, mock_gge, mock_add, mock_getaddrinfo, mock_enforce_quota):
        mock_enforce_quota.side_effect = exception.LimitExceeded
        mock_getaddrinfo.return_value = [
            ('', '', '', '', ('93.184.216.34', 80))]
        mock_gge.return_value = 'https://other.cloud.foo/image'
        glance_download_task = glance_download._DownloadGlanceImage(
            self.context, self.task.task_id, self.task_type,
            self.action_wrapper, ['foo'],
            'RegionTwo', uuidsentinel.remote_image, 'public')

        with mock.patch('urllib.request') as mock_request:
            mock_opener = mock.MagicMock()
            mock_opener.open.return_value = mock.MagicMock()
            mock_request.build_opener.return_value = mock_opener

            self.assertRaises(exception.LimitExceeded,
                              glance_download_task.execute, 2 * units.Mi)

            mock_add.assert_not_called()

    @mock.patch('glance.common.scripts.utils.open_external_uri')
    @mock.patch('glance.async_.utils.get_glance_endpoint')
    def test_glance_download_wrong_download_url(self, mock_gge,
                                                mock_open_external_uri):
        mock_open_external_uri.side_effect = exception.Invalid(
            'URI does not pass filtering')
        mock_gge.return_value = 'https://other.cloud.foo/image'
        glance_download_task = glance_download._DownloadGlanceImage(
            self.context, self.task.task_id, self.task_type,
            self.action_wrapper, ['foo'],
            'RegionTwo', uuidsentinel.remote_image, 'public')
        self.assertRaises(exception.Invalid,
                          glance_download_task.execute, 12345)
        mock_open_external_uri.assert_called_once()

    @mock.patch('glance.common.utils.socket.getaddrinfo')
    @mock.patch('glance.common.scripts.utils.open_external_uri')
    @mock.patch('glance.async_.utils.get_glance_endpoint')
    def test_glance_download_redirect_validation(self, mock_gge,
                                                 mock_open_external_uri,
                                                 mock_getaddrinfo):
        """Test redirect destinations are validated during image download."""
        mock_getaddrinfo.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, '',
             ('93.184.216.34', 80))]
        mock_gge.return_value = 'https://other.cloud.foo/image'
        glance_download_task = glance_download._DownloadGlanceImage(
            self.context, self.task.task_id, self.task_type,
            self.action_wrapper, ['foo'],
            'RegionTwo', uuidsentinel.remote_image, 'public')
        # Simulate redirect to disallowed URL rejected by external opener
        mock_open_external_uri.side_effect = exception.InvalidRedirect(
            "Redirect to disallowed URL: http://127.0.0.1:5000/")
        self.assertRaises(exception.InvalidRedirect,
                          glance_download_task.execute, 12345)
        mock_open_external_uri.assert_called_once()

    @mock.patch('glance.common.utils.socket.getaddrinfo')
    @mock.patch.object(filesystem.Store, 'add')
    @mock.patch('glance.common.scripts.utils.open_external_uri')
    @mock.patch('glance.async_.utils.get_glance_endpoint')
    def test_glance_download_uses_external_uri_opener(
            self, mock_gge, mock_open_external_uri, mock_add,
            mock_getaddrinfo):
        """Test that glance-download uses open_external_uri for fetches."""
        mock_getaddrinfo.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, '',
             ('93.184.216.34', 80))]
        mock_gge.return_value = 'https://other.cloud.foo/image'
        glance_download_task = glance_download._DownloadGlanceImage(
            self.context, self.task.task_id, self.task_type,
            self.action_wrapper, ['foo'],
            'RegionTwo', uuidsentinel.remote_image, 'public')
        mock_response = mock.MagicMock()
        mock_open_external_uri.return_value = mock_response
        mock_add.return_value = ["path", 12345]
        result = glance_download_task.execute(12345)
        mock_open_external_uri.assert_called_once()
        self.assertEqual("path", result)
        data_arg = mock_add.call_args[0][1]
        self.assertIsInstance(data_arg, common_utils.LimitingReader)
        self.assertIs(mock_response, data_arg.data.fd)

    @mock.patch('glance.common.utils.socket.getaddrinfo')
    @mock.patch.object(filesystem.Store, 'add')
    @mock.patch('glance.async_.utils.get_glance_endpoint')
    def test_glance_download_data_is_size_limited(self, mock_gge, mock_add,
                                                  mock_getaddrinfo):
        """Test that the fetched stream is wrapped with image_size_cap.

        This mirrors the same protection already applied to web-download
        (see bug 2160020): without it, a malicious or misbehaving remote
        Glance region could keep streaming data past whatever size it
        declared on the metadata call, holding this task (and its
        worker) busy indefinitely.
        """
        mock_getaddrinfo.return_value = [
            ('', '', '', '', ('93.184.216.34', 80))]
        mock_gge.return_value = 'https://other.cloud.foo/image'
        glance_download_task = glance_download._DownloadGlanceImage(
            self.context, self.task.task_id, self.task_type,
            self.action_wrapper, ['foo'],
            'RegionTwo', uuidsentinel.remote_image, 'public')
        with mock.patch('urllib.request') as mock_request:
            mock_opener = mock.MagicMock()
            mock_response = mock.MagicMock()
            mock_opener.open.return_value = mock_response
            mock_request.build_opener.return_value = mock_opener
            mock_add.return_value = ["path", 12345]
            glance_download_task.execute(12345)

            data_arg = mock_add.call_args[0][1]
            self.assertIsInstance(data_arg, common_utils.LimitingReader)
            self.assertEqual(CONF.image_size_cap, data_arg.limit)
            self.assertIs(mock_response, data_arg.data.fd)

    @mock.patch('glance.common.utils.socket.getaddrinfo')
    @mock.patch.object(filesystem.Store, 'add')
    @mock.patch('glance.async_.utils.get_glance_endpoint')
    def test_glance_download_aborts_on_size_cap_exceeded(
            self, mock_gge, mock_add, mock_getaddrinfo):
        """Test the fetch aborts once more than image_size_cap is read.

        Simulates a remote region that never stops streaming data: the
        wrapping LimitingReader must raise ImageSizeLimitExceeded once
        it has read past the configured cap, rather than allowing
        store.add() to read forever.
        """
        mock_getaddrinfo.return_value = [
            ('', '', '', '', ('93.184.216.34', 80))]
        mock_gge.return_value = 'https://other.cloud.foo/image'
        self.config(image_size_cap=units.Ki)
        glance_download_task = glance_download._DownloadGlanceImage(
            self.context, self.task.task_id, self.task_type,
            self.action_wrapper, ['foo'],
            'RegionTwo', uuidsentinel.remote_image, 'public')

        def consume_fully(image_id, data, size):
            # Simulate what a real store.add() implementation does:
            # read the data until it is exhausted (or raises).
            total = 0
            for chunk in data:
                total += len(chunk)
            return ["path", total]

        mock_add.side_effect = consume_fully

        with mock.patch('urllib.request') as mock_request:
            mock_opener = mock.MagicMock()
            # An oversized, finite response - larger than image_size_cap.
            mock_opener.open.return_value = io.BytesIO(
                b"*" * (2 * units.Ki))
            mock_request.build_opener.return_value = mock_opener
            self.assertRaises(exception.ImageSizeLimitExceeded,
                              glance_download_task.execute, 12345)
