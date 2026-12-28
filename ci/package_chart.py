"""Package helm/oan-farmer-app-service with this build's image, promote it to staging and publish it to oan-helm.

Run by the Jenkins stages of every develop and staging build. The steps are oan-helm's scripts/ci/app_chart.py;
this file only holds the constants of this repository and loads that file at OAN_HELM_REF:

    package_chart.py version   the chart version, also the image tag: <version>-develop.<BUILD_NUMBER> on develop,
                               <init.yaml version>-staging.<BUILD_NUMBER> on staging
    package_chart.py package   develop: writes built-chart/oan-grievance-ui-<version>.tgz with the image pinned by digest
    package_chart.py promote   staging: the develop chart of this source tree, its image also tagged for staging
    package_chart.py publish   adds built-chart/ to repository/<branch>/ of oan-helm
    package_chart.py gateway-package, gateway-publish   the same for the routes chart apisix/k8s (develop only)

On main the version is <__version__>-rc.<BUILD_NUMBER>, a release candidate for UAT: promote takes the staging chart of
this source tree, gateway-package the routes, and publish adds them to repository/staging/, the channel oan-helm keeps
-rc versions in. The UAT values are in oan-helm, environments/ati/values/.

See the docstring of app_chart.py for the environment each action needs.
"""

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OAN_HELM = "https://github.com/Centre-for-Open-Societal-Systems/oan-helm.git"
OAN_HELM_REF = "9e65eb8d78801c14d023355cdfc0cae730267423"

CONFIG = {
	"chart": "oan-farmer-app-service",
	"source_repository": "Centre-for-Open-Societal-Systems/oan_farmer_app_service",
	"release_name": "farmer-app",
	"release_namespace": "farmer-app",
	"values_overlay": "helm/environments/dev/oan-farmer-app-service.yaml",
	"image_path": "frappe.image",
	"version": {
		"file": "oan_farmer_app_service/__init__.py",
		"pattern": r'(?m)^__version__ = "(\d+\.\d+\.\d+)"$',
	},
	"promote": {
		"release_name": "farmer-app",
		"release_namespace": "farmer-app",
		"values_overlay": "helm/environments/staging/oan-farmer-app-service.yaml",
	},
	"gateway": {
		"chart": "oan-farmer-app-gateway",
		"source": "apisix/k8s",
		"release_name": "farmer-app-gateway",
		"values_overlay": "helm/environments/dev/oan-farmer-app-gateway.yaml",
	},
}


def load_app_chart(work):
	"""scripts/ci of oan-helm at OAN_HELM_REF, without its repository/ archives."""
	target = work / "oan-helm"
	for command in (
		["git", "clone", "--quiet", "--filter=blob:none", "--sparse", "--no-checkout", OAN_HELM, str(target)],
		["git", "sparse-checkout", "set", "scripts/ci"],
		["git", "checkout", "--quiet", OAN_HELM_REF],
	):
		subprocess.run(command, cwd=str(target if command[1] != "clone" else ROOT), check=True)
	spec = importlib.util.spec_from_file_location("oan_app_chart", target / "scripts/ci/app_chart.py")
	module = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(module)
	return module


def release_candidate(module, config, env):
	"""main: promote from the staging channel instead of develop, as -rc.<BUILD_NUMBER>, with the UAT values."""
	load_promote = module.load_promote

	def from_staging():
		promote = load_promote()
		promote.CHANNEL = promote.CHANNEL.replace("/repository/develop/", "/repository/staging/")
		return promote

	module.load_promote = from_staging
	uat = "environments/ati/values/%s.yaml"
	config = {
		**config,
		"promote": {**config["promote"], "values_overlay": uat % config["chart"]},
		"gateway": {**config["gateway"], "values_overlay": uat % config["gateway"]["chart"]},
	}
	return config, {**env, "BRANCH_NAME": "rc"}


if __name__ == "__main__":
	config, env = CONFIG, dict(os.environ)
	on_main = env.get("BRANCH_NAME") == "main"
	if on_main:
		OAN_HELM_REF = "main"  # the first app_chart.py versions know no version but -develop and -staging
	work = Path(tempfile.mkdtemp(prefix="oan-helm-"))
	try:
		app_chart = load_app_chart(work)
		if on_main:
			config, env = release_candidate(app_chart, config, env)
		sys.exit(app_chart.main(config, ROOT, env=env))
	finally:
		shutil.rmtree(str(work), ignore_errors=True)
