# Copyright (c) 2017 RedHat, Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or
# implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import copy
import importlib

import glance_store as g_store
from glance_store import capabilities as store_capabilities
from oslo_config import cfg
from oslo_log import log as logging
import oslo_serialization.jsonutils as json
import stevedore
import webob.exc

from glance.api import policy
from glance.api.v2 import policy as api_policy
from glance.async_.flows import api_image_import  # noqa: F401
from glance.common import exception
from glance.common import wsgi
import glance.db
from glance.i18n import _, _LW
from glance.quota import keystone as ks_quota

CONF = cfg.CONF

LOG = logging.getLogger(__name__)


class InfoController(object):
    def __init__(self, policy_enforcer=None):
        self.policy = policy_enforcer or policy.Enforcer()
        self._plugin_extensions = stevedore.ExtensionManager(
            'glance.image_import.plugins')

    def get_image_import(self, req):
        # TODO(jokke): All the rest of the boundaries should be implemented.
        import_methods = {
            'description': 'Import methods available.',
            'type': 'array',
            'value': CONF.get('enabled_import_methods')
        }

        return {
            'import-methods': import_methods
        }

    def _get_plugin_properties(self, plugin_name):
        try:
            ext = self._plugin_extensions[plugin_name]
        except KeyError:
            return {}

        mod = importlib.import_module(ext.plugin.__module__)

        plugin_opt_names = set()
        for attr in dir(mod):
            val = getattr(mod, attr)
            if isinstance(val, list) and val and isinstance(val[0], cfg.Opt):
                plugin_opt_names.update(opt.name for opt in val)

        if not plugin_opt_names:
            return {}

        for name in CONF:
            group = CONF[name]
            if not isinstance(group, cfg.ConfigOpts.GroupAttr):
                continue
            if plugin_opt_names.issubset(set(group)):
                return {opt: getattr(group, opt)
                        for opt in plugin_opt_names}

        return {}

    def get_image_import_detail(self, req):
        try:
            api_policy.DiscoveryAPIPolicy(
                req.context,
                enforcer=self.policy).import_info_detail()
        except exception.Forbidden as e:
            LOG.debug("User not permitted to view import details")
            raise webob.exc.HTTPForbidden(explanation=e.msg)

        response = self.get_image_import(req)
        response['plugins'] = [
            {
                'name': plugin_name,
                'properties': self._get_plugin_properties(plugin_name)
            }
            for plugin_name in CONF.image_import_opts.image_import_plugins
        ]
        return response

    def _get_base_stores(self):
        # TODO(abhishekk): This will be removed after config options
        # 'stores' and 'default_store' are removed.
        enabled_backends = CONF.enabled_backends
        if not enabled_backends:
            msg = _("Multi backend is not supported at this site.")
            raise webob.exc.HTTPNotFound(explanation=msg)

        backends = []
        for backend in enabled_backends:
            if backend.startswith("os_glance_"):
                continue

            stores = {}
            if enabled_backends[backend] == 'swift':
                conf_file = getattr(CONF, backend).swift_store_config_file
                multitenant = getattr(CONF, backend).swift_store_multi_tenant
                if multitenant and conf_file:
                    msg = ("The config options 'swift_store_multi_tenant' "
                           "and 'swift_store_config_file' are mutually "
                           "exclusive. If you intend to use multi-tenant "
                           "swift store, please make sure that you have "
                           "not set a swift configuration file with the "
                           "'swift_store_config_file' option. "
                           "Excluding `%s:%s` store details from the "
                           "response as it's not configured correctly."
                           % (backend, enabled_backends[backend]))
                    LOG.warning(_LW(msg))
                    continue
            stores['id'] = backend
            description = getattr(CONF, backend).store_description
            if description:
                stores['description'] = description
            if backend == CONF.glance_store.default_backend:
                stores['default'] = "true"
            # Check if http store is configured then mark it as read-only
            if enabled_backends[backend] == 'http':
                stores['read-only'] = "true"

            backends.append(stores)

        return backends

    @staticmethod
    def _report_ranged_reads(stores, store_details=None):
        for store in stores:
            if store_details is None:
                store_detail = g_store.get_store_from_store_identifier(
                    store['id'])
            else:
                store_detail = store_details[store['id']]
            store['read_random'] = store_detail.is_capable(
                store_capabilities.BitMasks.READ_RANDOM)
            if store['read_random']:
                store['max_concurrent_range_requests'] = (
                    CONF.max_concurrent_range_requests)

    def get_stores(self, req):
        backends = self._get_base_stores()
        self._report_ranged_reads(backends)

        return {'stores': backends}

    @staticmethod
    def _get_fsid_from_url(store_detail):
        fsid = None
        prefix = 'rbd://'
        url_prefix = store_detail.url_prefix
        # When fsid and pool info are not available,
        # url_prefix is same as prefix
        if url_prefix and url_prefix.startswith(
                prefix) and len(url_prefix) > len(prefix):
            # Remove last trailing forward slash
            url_prefix = (
                url_prefix[:-1] if url_prefix.endswith('/') else url_prefix)
            pieces = url_prefix[len(prefix):].split('/')
            # We expect the rbd store's url format to look like 'rbd://%s/%s/'
            # where the fsid is in the first position; if there are more than
            # 2 pieces, then something has changed in the driver code, so we
            # won't set the fsid
            if len(pieces) == 2:
                fsid = pieces[0]
        return fsid

    @staticmethod
    def _get_rbd_properties(store_detail):
        return {
            'chunk_size': store_detail.chunk_size,
            'pool': store_detail.pool,
            'thin_provisioning': store_detail.thin_provisioning,
            'fsid': InfoController._get_fsid_from_url(store_detail),
        }

    @staticmethod
    def _get_file_properties(store_detail):
        return {
            'data_dir': store_detail.datadir,
            'chunk_size': store_detail.chunk_size,
            'thin_provisioning': store_detail.thin_provisioning
        }

    @staticmethod
    def _get_cinder_properties(store_detail):
        return {
            'volume_type': store_detail.store_conf.cinder_volume_type,
            'use_multipath': store_detail.store_conf.cinder_use_multipath
        }

    @staticmethod
    def _get_swift_properties(store_detail):
        return {
            'container': getattr(store_detail, 'container', None),
            'large_object_size': store_detail.large_object_size,
            'large_object_chunk_size': store_detail.large_object_chunk_size
        }

    @staticmethod
    def _get_s3_properties(store_detail):
        return {
            's3_store_large_object_size':
            store_detail.s3_store_large_object_size,
            's3_store_large_object_chunk_size':
            store_detail.s3_store_large_object_chunk_size,
            's3_store_thread_pools':
            store_detail.s3_store_thread_pools
        }

    @staticmethod
    def _get_http_properties(store_detail):
        # NOTE(mrjoshi): Thre are no useful properties
        # to be exposed.
        return {}

    def get_stores_detail(self, req):
        enabled_backends = CONF.enabled_backends
        stores = self._get_base_stores()
        try:
            api_policy.DiscoveryAPIPolicy(
                req.context,
                enforcer=self.policy).stores_info_detail()

            store_mapper = {
                'rbd': self._get_rbd_properties,
                'file': self._get_file_properties,
                'cinder': self._get_cinder_properties,
                'swift': self._get_swift_properties,
                's3': self._get_s3_properties,
                'http': self._get_http_properties
            }

            store_details = {}
            for store in stores:
                store_type = enabled_backends[store['id']]
                store['type'] = store_type
                store_detail = g_store.get_store_from_store_identifier(
                    store['id'])
                store_details[store['id']] = store_detail
                store['properties'] = store_mapper.get(store_type)(
                    store_detail)
                store['weight'] = getattr(CONF, store['id']).weight
                store['temp_url_enabled'] = store_detail.is_capable(
                    store_capabilities.BitMasks.TEMP_URL)

            self._report_ranged_reads(stores, store_details)

        except exception.Forbidden as e:
            LOG.debug("User not permitted to view details")
            raise webob.exc.HTTPForbidden(explanation=e.msg)

        return {'stores': stores}

    def get_usage(self, req):
        project_usage = ks_quota.get_usage(req.context)
        return {'usage':
                {name: {'usage': usage.usage,
                        'limit': usage.limit}
                 for name, usage in project_usage.items()}}


class ResponseSerializer(wsgi.JSONResponseSerializer):
    def __init__(self, usage_schema=None):
        super(ResponseSerializer, self).__init__()
        self.schema = usage_schema or get_usage_schema()

    def get_usage(self, response, usage):
        body = json.dumps(self.schema.filter(usage), ensure_ascii=False)
        response.unicode_body = str(body)
        response.content_type = 'application/json'


_USAGE_SCHEMA = {
    'usage': {
        'type': 'object',
        'additionalProperties': False,
        'properties': {
            'image_size_total': {
                'type': 'object',
                'additionalProperties': False,
                'properties': {
                    'usage': {'type': 'integer'},
                    'limit': {'type': 'integer'},
                },
            },
            'image_count_total': {
                'type': 'object',
                'additionalProperties': False,
                'properties': {
                    'usage': {'type': 'integer'},
                    'limit': {'type': 'integer'},
                },
            },
            'image_stage_total': {
                'type': 'object',
                'additionalProperties': False,
                'properties': {
                    'usage': {'type': 'integer'},
                    'limit': {'type': 'integer'},
                },
            },
            'image_count_uploading': {
                'type': 'object',
                'additionalProperties': False,
                'properties': {
                    'usage': {'type': 'integer'},
                    'limit': {'type': 'integer'},
                },
            },
        },
    },
}


def get_usage_schema():
    return glance.schema.Schema('usage', copy.deepcopy(_USAGE_SCHEMA))


def create_resource():
    usage_schema = get_usage_schema()
    serializer = ResponseSerializer(usage_schema)
    return wsgi.Resource(InfoController(), None, serializer)
