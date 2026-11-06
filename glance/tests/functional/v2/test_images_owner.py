#    Copyright 2026 Red Hat, Inc.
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

"""Functional tests for changing image ownership via PATCH operations.

A non-admin project member must not be able to change the ``owner`` of an
image: the ownership of an object defines quota attribution and project
access. ``_do_replace`` rejects a ``replace /owner`` patch for non-admins
with 403; the ``add`` operation must be held to the same rule.
"""

import http.client as http

from oslo_serialization import jsonutils

from glance.tests.functional.v2.test_images import TENANT1
from glance.tests.functional.v2.test_images import TENANT2
from glance.tests.functional.v2.test_images import TestImagesSingleStore


class TestImagesPatchOwner(TestImagesSingleStore):

    def _create_private_image(self):
        response = self.api_post('/v2/images',
                                 headers=self._headers(),
                                 json={'name': 'patch-owner-image',
                                       'container_format': 'bare',
                                       'disk_format': 'raw',
                                       'visibility': 'private'})
        self.assertEqual(http.CREATED, response.status_code, response.text)
        image = jsonutils.loads(response.text)
        self.assertEqual(TENANT1, image['owner'])
        return image['id']

    def test_patch_image_replace_owner_forbidden_for_member(self):
        self.start_server()
        image_id = self._create_private_image()

        # CONTROL: a non-admin member of the owning project cannot
        # replace /owner - the guard in _do_replace returns 403.
        headers = self._headers(
            {'content-type': 'application/openstack-images-v2.1-json-patch'})
        response = self.api_patch(
            '/v2/images/%s' % image_id,
            [{'op': 'replace', 'path': '/owner', 'value': TENANT2}],
            headers=headers)
        self.assertEqual(http.FORBIDDEN, response.status_code, response.text)

    def test_patch_image_add_owner_forbidden_for_member(self):
        self.start_server()
        image_id = self._create_private_image()

        # A non-admin member of the owning project must not be able to
        # transfer ownership with the 'add' operation either.
        headers = self._headers(
            {'content-type': 'application/openstack-images-v2.1-json-patch'})
        response = self.api_patch(
            '/v2/images/%s' % image_id,
            [{'op': 'add', 'path': '/owner', 'value': TENANT2}],
            headers=headers)
        self.assertEqual(http.FORBIDDEN, response.status_code, response.text)

        # Ownership must be unchanged: the owning member still sees the
        # image with the original owner, and the target project does not
        # see it at all.
        response = self.api_get('/v2/images/%s' % image_id,
                                headers=self._headers())
        self.assertEqual(http.OK, response.status_code)
        self.assertEqual(TENANT1, jsonutils.loads(response.text)['owner'])

        victim_headers = self._headers({'X-Tenant-Id': TENANT2})
        response = self.api_get('/v2/images/%s' % image_id,
                                headers=victim_headers)
        self.assertEqual(http.NOT_FOUND, response.status_code)

    def test_patch_image_add_owner_with_community_forbidden_for_member(self):
        self.start_server()
        image_id = self._create_private_image()

        # Pairing the owner change with a member-allowed visibility change
        # (community) bypasses even the database-layer visibility re-check
        # that blocks a plain 'add /owner': a community image is visible to
        # every authenticated user, so the post-update check passes and the
        # ownership transfer commits.  This is the exploitable form of the
        # missing 'add' guard observed on live deployments.
        headers = self._headers(
            {'content-type': 'application/openstack-images-v2.1-json-patch'})
        response = self.api_patch(
            '/v2/images/%s' % image_id,
            [{'op': 'add', 'path': '/visibility', 'value': 'community'},
             {'op': 'add', 'path': '/owner', 'value': TENANT2}],
            headers=headers)
        self.assertEqual(http.FORBIDDEN, response.status_code, response.text)

        # Ownership must be unchanged.
        response = self.api_get('/v2/images/%s' % image_id,
                                headers=self._headers())
        self.assertEqual(http.OK, response.status_code)
        image = jsonutils.loads(response.text)
        self.assertEqual(TENANT1, image['owner'])
        self.assertEqual('private', image['visibility'])

        victim_headers = self._headers({'X-Tenant-Id': TENANT2})
        response = self.api_get('/v2/images/%s' % image_id,
                                headers=victim_headers)
        self.assertEqual(http.NOT_FOUND, response.status_code)
