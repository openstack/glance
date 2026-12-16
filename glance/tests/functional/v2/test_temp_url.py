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

import datetime
import http.client as http
from unittest import mock
import uuid

import glance_store
from glance_store._drivers import filesystem
from glance_store import capabilities
import oslo_policy.policy

from glance.api import policy
import glance.notifier
from glance.tests import functional


EXPIRES_AT = datetime.datetime(2030, 1, 2, 3, 4, 5,
                               tzinfo=datetime.timezone.utc)
EXPIRES_AT_ISO = '2030-01-02T03:04:05Z'
TEMP_URL_STORE = 'store2'


@capabilities.check
def get_temp_url(store, location, context=None):
    """Stand-in for a driver that gives temporary URLs.

    File stores do not give temporary URLs. This is put in the place of
    the file driver's get_temp_url, behind the same capability check.
    """
    return ('https://tempurl.example.com%s?sig=secret' %
            location.store_location.path, EXPIRES_AT)


class TempURLTestMixin(object):
    """Gives the TEMP_URL capability to store2 and fakes its URLs."""

    def setup_temp_url_store(self):
        store = glance_store.get_store_from_store_identifier(TEMP_URL_STORE)
        store.set_capabilities(capabilities.BitMasks.TEMP_URL)
        self.addCleanup(store.unset_capabilities,
                        capabilities.BitMasks.TEMP_URL)
        patcher = mock.patch.object(filesystem.Store, 'get_temp_url',
                                    get_temp_url)
        patcher.start()
        self.addCleanup(patcher.stop)

    def set_policy_rules(self, rules):
        self.policy.set_rules(
            oslo_policy.policy.Rules.from_dict(rules),
            overwrite=True)

    def _create_in_store(self, store=TEMP_URL_STORE, visibility=None):
        """Create an image and upload its data to one store."""
        data = {'name': 'foo', 'container_format': 'bare',
                'disk_format': 'raw'}
        if visibility:
            data['visibility'] = visibility
        resp = self.api_post('/v2/images', json=data)
        self.assertEqual(http.CREATED, resp.status_code, resp.text)
        image_id = resp.json['id']
        resp = self.api_put(
            '/v2/images/%s/file' % image_id,
            headers={'Content-Type': 'application/octet-stream',
                     'X-Image-Meta-Store': store},
            data=b'IMAGEDATA')
        self.assertEqual(http.NO_CONTENT, resp.status_code, resp.text)
        return image_id

    def _temp_url(self, image_id, store=TEMP_URL_STORE, headers=None):
        return self.api_get('/v2/stores/%s/%s/tempurl' % (store, image_id),
                            headers=headers)


class TestImageTempURL(TempURLTestMixin, functional.SynchronousAPIBase):

    def setUp(self):
        super(TestImageTempURL, self).setUp()
        self.policy = policy.Enforcer(suppress_deprecation_warnings=True)
        self.setup_temp_url_store()

    def start_server(self):
        with mock.patch.object(policy, 'Enforcer') as mock_enf:
            mock_enf.return_value = self.policy
            super(TestImageTempURL, self).start_server(enable_cache=False)

    def _member_headers(self, tenant=None, service=False, roles='member'):
        headers = {'X-Roles': roles,
                   'X-Tenant-Id': tenant or self.TENANT,
                   'X-User-Id': str(uuid.uuid4())}
        if service:
            headers['X-Service-Roles'] = 'service'
        return headers

    def test_get_temp_url(self):
        self.start_server()
        image_id = self._create_in_store()
        stores = self.api_get('/v2/images/%s' % image_id).json['stores']
        self.assertEqual(TEMP_URL_STORE, stores)

        with mock.patch.object(glance.notifier.Notifier, 'info') as m_info:
            resp = self._temp_url(image_id)

        self.assertEqual(http.OK, resp.status_code, resp.text)
        self.assertEqual('application/json', resp.content_type)
        self.assertEqual('no-store', resp.headers['Cache-Control'])
        temp_url = 'https://tempurl.example.com%s/%s?sig=secret' % (
            self._store_dir(TEMP_URL_STORE), image_id)
        self.assertEqual({'image_id': image_id,
                          'store_id': TEMP_URL_STORE,
                          'temp_url': temp_url,
                          'expires_at': EXPIRES_AT_ISO}, resp.json)

        m_info.assert_called_once_with('image.temp_url', {
            'image_id': image_id,
            'owner_id': self.TENANT,
            'store_id': TEMP_URL_STORE,
            'expires_at': EXPIRES_AT_ISO,
            'receiver_tenant_id': self.TENANT,
            'receiver_user_id': self._headers()['X-User-Id'],
        })

    def test_get_temp_url_from_copy_in_capable_store(self):
        # The image is in two stores, but only one gives temporary URLs.
        self.start_server()
        image_id = self._create_in_store(store='store1')
        resp = self.api_post(
            '/v2/images/%s/import' % image_id,
            json={'method': {'name': 'copy-image'},
                  'stores': [TEMP_URL_STORE]})
        self.assertEqual(http.ACCEPTED, resp.status_code, resp.text)
        image = self._wait_for_import(image_id)
        self.assertEqual({'store1', TEMP_URL_STORE},
                         set(image['stores'].split(',')))

        resp = self._temp_url(image_id)
        self.assertEqual(http.OK, resp.status_code, resp.text)
        self.assertEqual(TEMP_URL_STORE, resp.json['store_id'])
        self.assertIn(self._store_dir(TEMP_URL_STORE), resp.json['temp_url'])

        resp = self._temp_url(image_id, store='store1')
        self.assertEqual(http.CONFLICT, resp.status_code, resp.text)

    def test_get_temp_url_store_not_capable(self):
        self.start_server()
        image_id = self._create_in_store(store='store1')
        with mock.patch.object(glance.notifier.Notifier, 'info') as m_info:
            resp = self._temp_url(image_id, store='store1')
        self.assertEqual(http.CONFLICT, resp.status_code, resp.text)
        m_info.assert_not_called()

    def test_get_temp_url_not_in_store(self):
        self.start_server()
        image_id = self._create_in_store(store='store1')
        with mock.patch.object(glance.notifier.Notifier, 'info') as m_info:
            resp = self._temp_url(image_id)
        self.assertEqual(http.NOT_FOUND, resp.status_code, resp.text)
        m_info.assert_not_called()

    def test_get_temp_url_unknown_store(self):
        self.start_server()
        image_id = self._create_in_store()
        resp = self._temp_url(image_id, store='nonexistent')
        self.assertEqual(http.BAD_REQUEST, resp.status_code, resp.text)

    def test_get_temp_url_no_image(self):
        self.start_server()
        resp = self._temp_url(str(uuid.uuid4()))
        self.assertEqual(http.NOT_FOUND, resp.status_code, resp.text)

    def test_get_temp_url_non_active(self):
        self.start_server()
        resp = self._create()
        self.assertEqual(http.CREATED, resp.status_code, resp.text)
        image_id = resp.json['id']
        resp = self._temp_url(image_id)
        self.assertEqual(http.CONFLICT, resp.status_code, resp.text)

    def test_get_temp_url_deactivated(self):
        self.start_server()
        image_id = self._create_in_store()
        resp = self.api_post('/v2/images/%s/actions/deactivate' % image_id)
        self.assertEqual(http.NO_CONTENT, resp.status_code, resp.text)
        resp = self._temp_url(image_id)
        self.assertEqual(http.CONFLICT, resp.status_code, resp.text)

    def test_get_temp_url_method_not_allowed(self):
        self.start_server()
        image_id = self._create_in_store()
        path = '/v2/stores/%s/%s/tempurl' % (TEMP_URL_STORE, image_id)
        for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            resp = self.api_request(method, path)
            self.assertEqual(http.METHOD_NOT_ALLOWED, resp.status_code,
                             method)
            self.assertEqual('GET', resp.headers['Allow'])

    def test_get_temp_url_body_rejected(self):
        self.start_server()
        image_id = self._create_in_store()
        resp = self.api_get(
            '/v2/stores/%s/%s/tempurl' % (TEMP_URL_STORE, image_id),
            json={'foo': 'bar'})
        self.assertEqual(http.BAD_REQUEST, resp.status_code, resp.text)

    def test_discovery_temp_url_enabled(self):
        self.start_server()
        stores = self.api_get('/v2/info/stores/detail').json['stores']
        enabled = {store['id']: store['temp_url_enabled']
                   for store in stores}
        self.assertEqual({'store1': False, 'store2': True, 'store3': False},
                         enabled)

    def test_get_temp_url_default_policy(self):
        self.start_server()
        image_id = self._create_in_store()

        # Project member without the service role
        resp = self._temp_url(image_id, headers=self._member_headers())
        self.assertEqual(http.FORBIDDEN, resp.status_code, resp.text)

        # Project member with the service role in the service token
        resp = self._temp_url(image_id,
                              headers=self._member_headers(service=True))
        self.assertEqual(http.OK, resp.status_code, resp.text)

        # The service role in the user token works too
        resp = self._temp_url(image_id,
                              headers=self._member_headers(
                                  roles='member,service'))
        self.assertEqual(http.OK, resp.status_code, resp.text)

        # Project reader with the service role: can see the image, but not
        # download it
        resp = self._temp_url(image_id,
                              headers=self._member_headers(
                                  roles='reader', service=True))
        self.assertEqual(http.FORBIDDEN, resp.status_code, resp.text)

        # Member of another project with the service role: the service
        # token does not give access to the image
        resp = self._temp_url(image_id,
                              headers=self._member_headers(
                                  tenant=str(uuid.uuid4()), service=True))
        self.assertEqual(http.NOT_FOUND, resp.status_code, resp.text)

    def test_get_temp_url_default_policy_other_project(self):
        self.start_server()
        other = str(uuid.uuid4())
        other_headers = self._member_headers(tenant=other, service=True)

        public_id = self._create_in_store(visibility='public')
        resp = self._temp_url(public_id, headers=other_headers)
        self.assertEqual(http.OK, resp.status_code, resp.text)

        shared_id = self._create_in_store(visibility='shared')
        resp = self._temp_url(shared_id, headers=other_headers)
        self.assertEqual(http.NOT_FOUND, resp.status_code, resp.text)
        resp = self.api_post('/v2/images/%s/members' % shared_id,
                             json={'member': other})
        self.assertEqual(http.OK, resp.status_code, resp.text)
        resp = self._temp_url(shared_id, headers=other_headers)
        self.assertEqual(http.OK, resp.status_code, resp.text)

        # Receiver in the notification is the caller, not the owner
        with mock.patch.object(glance.notifier.Notifier, 'info') as m_info:
            resp = self._temp_url(shared_id, headers=other_headers)
        self.assertEqual(http.OK, resp.status_code, resp.text)
        payload = m_info.call_args[0][1]
        self.assertEqual(self.TENANT, payload['owner_id'])
        self.assertEqual(other, payload['receiver_tenant_id'])
        self.assertEqual(other_headers['X-User-Id'],
                         payload['receiver_user_id'])

    def test_get_temp_url_policy(self):
        self.start_server()
        image_id = self._create_in_store()
        allowed = {'get_image': '', 'download_image': '',
                   'download_from_store': '', 'generate_image_temp_url': ''}

        self.set_policy_rules(allowed)
        resp = self._temp_url(image_id)
        self.assertEqual(http.OK, resp.status_code, resp.text)

        for denied in ('download_image', 'download_from_store',
                       'generate_image_temp_url'):
            # The image can be seen, so denying any policy gives 403
            self.set_policy_rules(dict(allowed, **{denied: '!'}))
            resp = self._temp_url(image_id)
            self.assertEqual(http.FORBIDDEN, resp.status_code, denied)

        for denied in ('download_image', 'download_from_store'):
            # The image can not be seen either, so it is hidden with 404
            self.set_policy_rules(dict(allowed,
                                       **{denied: '!', 'get_image': '!'}))
            resp = self._temp_url(image_id)
            self.assertEqual(http.NOT_FOUND, resp.status_code, denied)

        # get_image is not needed to get a URL: it only decides between
        # 403 and 404 when a policy denies it
        self.set_policy_rules(dict(allowed, get_image='!'))
        resp = self._temp_url(image_id)
        self.assertEqual(http.OK, resp.status_code, resp.text)

    def test_get_temp_url_policy_before_status(self):
        # A caller who is denied must not learn the image status from 409
        self.start_server()
        resp = self._create()
        self.assertEqual(http.CREATED, resp.status_code, resp.text)
        image_id = resp.json['id']
        allowed = {'get_image': '', 'download_image': '',
                   'download_from_store': '', 'generate_image_temp_url': ''}

        self.set_policy_rules(allowed)
        resp = self._temp_url(image_id)
        self.assertEqual(http.CONFLICT, resp.status_code, resp.text)

        self.set_policy_rules(dict(allowed, **{'download_image': '!'}))
        resp = self._temp_url(image_id)
        self.assertEqual(http.FORBIDDEN, resp.status_code, resp.text)

        self.set_policy_rules(dict(allowed, **{'download_image': '!',
                                   'get_image': '!'}))
        resp = self._temp_url(image_id)
        self.assertEqual(http.NOT_FOUND, resp.status_code, resp.text)


class TestImageTempURLSingleStore(functional.SynchronousAPIBase):

    def setUp(self):
        super(TestImageTempURLSingleStore, self).setUp(single_store=True)

    def test_get_temp_url_no_multistore(self):
        self.start_server(enable_cache=False)
        resp = self._create()
        self.assertEqual(http.CREATED, resp.status_code, resp.text)
        image_id = resp.json['id']
        resp = self.api_get('/v2/stores/store1/%s/tempurl' % image_id)
        self.assertEqual(http.NOT_FOUND, resp.status_code, resp.text)
