# manage-engine-case-sync
Containerized version of the Sync service between Stellar Cyber Cases and Manage Engine Service Desk tickets

There are 2 important files associated with the Sync service that are contained in this repository and templates have been provided for each:
- config.yaml:
  * affects the behavior of the sync service (items to be sync'd between stellar and manage engine)
- me-sync.env:
  * credentials (users / api keys) need to query the Stellar Cyber instance and the Manage Engine service
 
## Directions:

1. Clone this project on a target machine running docker
   
    ```git clone git@github.com:scse-tools/manage-engine-sync.git```

2. Navigate to the cloned repo and build the docker image
   
    ```docker build -t manage-engine-case-sync .```

3. Create a directory on the docker machine that will contain the config. This diredtory will be bind mounted to the container at runtime.

   ```mkdir /some/config/directory```

4. Copy the config template to the config directory named above and edit. All directives within the config file are commented as to behavior and expected values.

   ```cp config_template.yaml /some/config/directory/config.yaml```
   
   ```vi /some/config/directory/config.yaml```
    
    - Placing this directive in the config will provide a test run rather than attempt to sync
    `DRY_RUN: 1`

5. Create a highly protected directory to store the environmental variables that contain all the credentials needed for the service.

   ```mkdir /some/protected/directory```

6. Copy the env template to the protected directory and edit.

   ```cp me-sync_template.env /some/protected/directory/me-sync.env```
   
   ```vi /some/protected/directory/me-sync.env```

7. Run the docker image using a bind mount to point to the config directory.
   - Replace **</some/config/directory>** with the local directory used in step 3/4.
   - Replace **</some/protected/directory>** with the local directory used in step 5/6.

   ```docker run --restart unless-stopped -d --mount type=bind,source=</some/config/directory>,target=/app/data --env-file </some/protected/directory>/me-sync.env manage-engine-case-sync:latest```

   Logs are stored in a `run.log` file within the config directory

   
 

    
